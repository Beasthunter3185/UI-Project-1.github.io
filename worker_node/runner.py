"""Model backends. Add one by implementing Runner; the executor needs nothing else."""

import json
import time
from collections.abc import Callable
from typing import Protocol

import httpx

from coordinator.usage import Completion, from_ollama

from .thinking import Abilities, split


class RunnerError(Exception):
    """The backend could not produce a complete response."""


class TransientRunnerError(RunnerError):
    """Connection trouble, a timeout or a server error: worth trying again."""


class PromptTooLong(RunnerError):
    """The prompt does not fit in the model's context. The same prompt will never fit here."""


class Runner(Protocol):
    async def list_models(self) -> list[str]:
        """Installed models. Raises RunnerError if the backend is unreachable."""

    async def generate(self, prompt: str, model: str, check: Callable[[], None], **options) -> str:
        """options (think, images, form) are only given while a crew file is in use (crew.py).

        Call check() while working; it raises when the job must stop.

        Must also stop promptly when the surrounding asyncio task is cancelled.
        May return a usage.Completion to report token counts; a plain str reports none.
        """

    async def aclose(self) -> None: ...


def _failure(detail: str, transient: bool) -> RunnerError:
    """The exception for an error Ollama reported, as an HTTP status or inside the stream."""
    if "context length" in detail.lower() or "context size" in detail.lower():
        return PromptTooLong("the prompt is longer than this PC's model context; "
                             "raise WORKER_CONTEXT_TOKENS or make the task smaller")
    return (TransientRunnerError if transient else RunnerError)(f"Ollama {detail}")


class OllamaRunner:
    def __init__(self, base_url: str, context_tokens: int | None = None):
        self._context_tokens = context_tokens  # None: whatever Ollama itself is set to.
        self._abilities: dict[str, Abilities] = {}
        self.streamed = 0  # Chunks of the answer being written. One task runs at a time.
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
            # On Windows Ollama can report far less than a loaded model really takes, which
            # made the model look like another program's memory. Count at least its file size.
            used = sum(max(m.get("size_vram") or 0, sizes.get(m.get("name")) or 0) for m in loaded)
            return used // 1024**2, size and size // 1024**2
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return 0, None

    async def abilities(self, model: str) -> Abilities | None:
        """What the model can do and how it may think. None if Ollama does not say."""
        if model not in self._abilities:
            try:
                reply = await self._http.post("/api/show", json={"model": model}, timeout=10)
                reply.raise_for_status()
                shown = reply.json()
                self._abilities[model] = Abilities(capabilities=shown.get("capabilities") or [],
                                                   values=(shown.get("thinking") or {}).get("values"))
            except (httpx.HTTPError, ValueError, AttributeError):
                return None  # Not kept: the next call asks again.
        return self._abilities[model]

    async def unload(self, model: str) -> None:
        """Free its graphics memory now. Best effort: Ollama also does it by itself later."""
        try:
            await self._http.post("/api/generate", json={"model": model, "keep_alive": 0}, timeout=30)
        except httpx.HTTPError:
            pass

    async def generate(self, prompt: str, model: str, check: Callable[[], None], *,
                       think: bool | str | None = None, images: list[str] | None = None,
                       form: dict | None = None) -> str:
        parts: list[str] = []
        # Ollama keeps reasoning and tool calls apart from the text, so "" may not be all there was.
        thinking, calls = [], []
        self.streamed = 0
        # By default Ollama drops the start of a prompt that does not fit, and of the text so far
        # when an answer outgrows the context. Both off: it refuses the prompt, or stops the
        # answer with done_reason "length".
        body = {"model": model, "prompt": prompt, "stream": True, "truncate": False, "shift": False}
        if self._context_tokens:
            body["options"] = {"num_ctx": self._context_tokens}
        # Left out unless set, so that the model's own defaults apply. think may be False.
        body |= {name: value for name, value in (("think", think), ("images", images), ("format", form))
                 if value is not None}
        started = time.monotonic()  # Only used if Ollama does not time the generation.
        try:
            # Leaving this block (including by cancellation) closes the connection,
            # which makes Ollama stop generating.
            async with self._http.stream("POST", "/api/generate", json=body) as response:
                if response.is_error:
                    detail = (await response.aread()).decode(errors="replace")[:200]
                    raise _failure(f"HTTP {response.status_code}: {detail}",
                                   transient=response.status_code >= 500)
                async for line in response.aiter_lines():
                    check()
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise _failure(f"error: {chunk['error']}", transient=False)
                    parts.append(chunk.get("response", ""))
                    self.streamed = len(parts)
                    thinking.append(chunk.get("thinking") or "")
                    calls += [c["function"] for c in chunk.get("tool_calls") or []
                              if isinstance(c, dict) and isinstance(c.get("function"), dict)]
                    if chunk.get("done"):
                        text, thought = "".join(parts), "".join(thinking)
                        if not thought:  # Drafts in it must not be taken for the answer.
                            thought, text = split(text)
                        answer = Completion(text,
                                            from_ollama(chunk, time.monotonic() - started),
                                            truncated=chunk.get("done_reason") == "length")
                        answer.thinking, answer.calls = thought, tuple(calls)
                        return answer
        except httpx.TransportError as exc:  # Refused, reset or timed out.
            raise TransientRunnerError(f"Ollama unreachable: {exc!r}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise RunnerError(f"Ollama stream failed: {exc!r}") from exc
        raise TransientRunnerError("Ollama stream ended before completion")

    async def aclose(self) -> None:
        await self._http.aclose()
