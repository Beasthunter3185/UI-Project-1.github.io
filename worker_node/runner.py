"""Model backends. Add one by implementing Runner; the executor needs nothing else."""

import json
import time
from collections.abc import Callable
from typing import Protocol

import httpx

from coordinator.usage import Completion, from_ollama


class RunnerError(Exception):
    """The backend could not produce a complete response."""


class TransientRunnerError(RunnerError):
    """Connection trouble, a timeout or a server error: worth trying again."""


class Runner(Protocol):
    async def list_models(self) -> list[str]:
        """Installed models. Raises RunnerError if the backend is unreachable."""

    async def generate(self, prompt: str, model: str, check: Callable[[], None]) -> str:
        """Call check() while working; it raises when the job must stop.

        Must also stop promptly when the surrounding asyncio task is cancelled.
        May return a usage.Completion to report token counts; a plain str reports none.
        """

    async def aclose(self) -> None: ...


class OllamaRunner:
    def __init__(self, base_url: str, num_ctx: int | None = None):
        # Sent as options.num_ctx on every request; without it Ollama may use 4,096 tokens and
        # silently drop the start of a longer prompt (context.py). None leaves it to Ollama.
        # The same value every time, so Ollama does not reload the model between requests.
        self.num_ctx = num_ctx or None
        # The long read timeout covers cold model loads; lease checks cancel sooner.
        # trust_env=False keeps prompts away from any system HTTP proxy.
        self._http = httpx.AsyncClient(
            base_url=base_url, timeout=httpx.Timeout(300, connect=5), trust_env=False)

    async def list_models(self) -> list[str]:
        try:
            response = await self._http.get("/api/tags", timeout=5)
            response.raise_for_status()
            return [model["name"] for model in response.json()["models"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise RunnerError(f"Ollama unavailable: {exc!r}") from exc

    async def memory(self, model: str) -> tuple[int, int | None]:
        """(graphics memory Ollama uses now, size of this model), both in MB. For load.py only."""
        try:
            loaded = (await self._http.get("/api/ps", timeout=3)).json().get("models") or []
            known = (await self._http.get("/api/tags", timeout=3)).json().get("models") or []
            sizes = {m["name"]: m["size"] for m in known}
            size = sizes.get(model) or sizes.get(f"{model}:latest")
            return sum(m.get("size_vram") or 0 for m in loaded) // 1024**2, size and size // 1024**2
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return 0, None

    async def generate(self, prompt: str, model: str, check: Callable[[], None]) -> str:
        parts: list[str] = []
        body = {"model": model, "prompt": prompt, "stream": True}
        if self.num_ctx:
            body["options"] = {"num_ctx": self.num_ctx}
        started = time.monotonic()  # Only used if Ollama does not time the generation.
        try:
            # Leaving this block (including by cancellation) closes the connection,
            # which makes Ollama stop generating.
            async with self._http.stream("POST", "/api/generate", json=body) as response:
                if response.is_error:
                    detail = (await response.aread()).decode(errors="replace")[:200]
                    kind = TransientRunnerError if response.status_code >= 500 else RunnerError
                    raise kind(f"Ollama HTTP {response.status_code}: {detail}")
                async for line in response.aiter_lines():
                    check()
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise RunnerError(f"Ollama: {chunk['error']}")
                    parts.append(chunk.get("response", ""))
                    if chunk.get("done"):
                        return Completion("".join(parts),
                                          from_ollama(chunk, time.monotonic() - started),
                                          truncated=chunk.get("done_reason") == "length")
        except httpx.TransportError as exc:  # Refused, reset or timed out.
            raise TransientRunnerError(f"Ollama unreachable: {exc!r}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise RunnerError(f"Ollama stream failed: {exc!r}") from exc
        raise TransientRunnerError("Ollama stream ended before completion")

    async def aclose(self) -> None:
        await self._http.aclose()
