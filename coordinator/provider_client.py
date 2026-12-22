"""One chat completion from a cloud provider, with bounded retries.

Errors carry a status code or exception type. The one exception is HTTP 400/404/422,
where a short upstream message (e.g. "model has been decommissioned") is attached after
`runtime_keys.snippet` has redacted keys and truncated it.
"""

import asyncio
import json
import time

import httpx

from . import runtime_keys, usage
from .providers import Kind

ATTEMPTS = 3
BACKOFF_SECONDS = 1.0
MAX_WAIT_SECONDS = 30.0
TIMEOUT = httpx.Timeout(120, connect=10)
MAX_TOKENS = 4096  # Bounds what one task can spend.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
DIAGNOSTIC_STATUSES = (400, 404, 422)  # Usually a bad or retired model id.
MAX_ERROR_BYTES = 4096


class ProviderUnavailable(Exception):
    """Rate limit, server error, timeout or connection trouble. Worth retrying later."""


class ProviderRateLimited(ProviderUnavailable):
    """HTTP 429. Not retried in-call: the caller backs the whole provider off instead."""

    def __init__(self, retry_after: float | None = None):
        super().__init__("provider rate limited (HTTP 429)")
        self.retry_after = retry_after


class ProviderRejected(Exception):
    """The request will not succeed until someone changes the key, model or prompt."""


def _request(row, model: str, prompt: str, key: str) -> tuple[str, dict, dict]:
    if row["kind"] == Kind.GEMINI:
        return (f"{row['base_url']}/models/{model.removeprefix('models/')}:generateContent",
                {"x-goog-api-key": key},
                {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"maxOutputTokens": MAX_TOKENS}})
    return (f"{row['base_url']}/chat/completions", {"Authorization": f"Bearer {key}"},
            {"model": model, "messages": [{"role": "user", "content": prompt}],
             "max_tokens": MAX_TOKENS})


def _text(kind: str, data: dict) -> str:
    try:
        if kind == Kind.GEMINI:
            parts = data["candidates"][0].get("content", {}).get("parts", [])
            return "".join(part.get("text", "") for part in parts)
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ProviderRejected("unexpected response shape") from None


def error_detail(raw: bytes) -> str:
    """The upstream error message, sanitized and truncated; "" if there is none."""
    text = raw.decode("utf-8", errors="replace")
    try:
        error = json.loads(text).get("error", "")
        text = error.get("message", "") if isinstance(error, dict) else str(error)
    except (ValueError, AttributeError):
        pass  # Not JSON: use the raw text.
    return runtime_keys.snippet(text)


async def _once(client: httpx.AsyncClient, url: str, headers: dict, body: dict):
    """Return (status, parsed JSON or None, Retry-After, error detail), capping reads."""
    async with client.stream("POST", url, headers=headers, json=body) as response:
        if not response.is_success:
            detail = b""
            if response.status_code in DIAGNOSTIC_STATUSES:
                async for chunk in response.aiter_bytes():
                    detail += chunk
                    if len(detail) >= MAX_ERROR_BYTES:
                        break
            return (response.status_code, None, response.headers.get("retry-after", ""),
                    error_detail(detail[:MAX_ERROR_BYTES]) if detail else "")
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data += chunk
            if len(data) > MAX_RESPONSE_BYTES:
                raise ProviderRejected("response exceeds the size limit")
    return response.status_code, httpx.Response(200, content=bytes(data)).json(), "", ""


async def complete(row, model: str, prompt: str, key: str,
                   transport: httpx.AsyncBaseTransport | None = None,
                   on_attempt=None) -> usage.Completion:
    """`on_attempt()` is called before every real HTTP request (for the rpm window).

    The returned text carries `.usage`, timed over the successful request only.
    """
    url, headers, body = _request(row, model, prompt, key)
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT,
                                 trust_env=False) as client:
        for attempt in range(1, ATTEMPTS + 1):
            wait = BACKOFF_SECONDS * 2 ** (attempt - 1)
            try:
                if on_attempt:
                    on_attempt()
                started = time.monotonic()
                status, data, retry_after, detail = await _once(client, url, headers, body)
                if data is not None:
                    elapsed = time.monotonic() - started
                    return usage.Completion(_text(row["kind"], data),
                                            usage.from_cloud(row["kind"], data, elapsed))
                if status == 429:  # A retry storm starts here: let the runner back off.
                    raise ProviderRateLimited(float(retry_after) if retry_after.isdigit() else None)
                if status < 500:
                    raise ProviderRejected(
                        f"provider returned HTTP {status}" + (f": {detail}" if detail else ""))
                problem = f"HTTP {status}"
                if retry_after.isdigit():
                    wait = max(wait, float(retry_after))
            except httpx.TransportError as exc:
                problem = type(exc).__name__
            except (httpx.HTTPError, ValueError) as exc:
                raise ProviderRejected(f"bad response: {type(exc).__name__}") from None
            if attempt < ATTEMPTS:
                await asyncio.sleep(min(wait, MAX_WAIT_SECONDS))
    raise ProviderUnavailable(f"provider unavailable ({problem})")
