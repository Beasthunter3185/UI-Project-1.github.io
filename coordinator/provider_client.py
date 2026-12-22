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
# Models that think first count it against the same limit, so 4096 could end a review
# mid-sentence. Groq stays low: its free tier refuses prompt + limit over a per-minute budget.
OUTPUT_LIMITS = {Kind.GEMINI: 16384, Kind.OPENROUTER: 8192}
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


class ProviderBusy(ProviderUnavailable):
    """Our own request limit is reached. Nothing was sent, so waiting costs the task nothing."""

    def __init__(self):
        super().__init__("provider is at its request limit or cooling down")


class ProviderRejected(Exception):
    """The request will not succeed until someone changes the key, model or prompt."""


def _request(row, model: str, prompt: str, key: str) -> tuple[str, dict, dict]:
    limit = OUTPUT_LIMITS.get(row["kind"], MAX_TOKENS)
    if row["kind"] == Kind.GEMINI:
        return (f"{row['base_url']}/models/{model.removeprefix('models/')}:generateContent",
                {"x-goog-api-key": key},
                {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"maxOutputTokens": limit}})
    return (f"{row['base_url']}/chat/completions", {"Authorization": f"Bearer {key}"},
            {"model": model, "messages": [{"role": "user", "content": prompt}],
             "max_tokens": limit})


def _text(kind: str, data: dict) -> tuple[str, bool]:
    """The answer, and whether the output limit cut it off."""
    try:
        if kind == Kind.GEMINI:
            found = data["candidates"][0]
            parts = found.get("content", {}).get("parts", [])
            return ("".join(p.get("text", "") for p in parts if not p.get("thought")),
                    found.get("finishReason") == "MAX_TOKENS")
        found = data["choices"][0]
        return found["message"]["content"] or "", found.get("finish_reason") == "length"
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


def _hidden_error(data) -> int | None:
    """The status OpenRouter puts inside an HTTP 200 when the model behind it failed."""
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    error = data.get("error") or (first.get("error") if isinstance(first, dict) else None)
    if not error:
        return None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, int) and 400 <= code <= 599 else 502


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
    parsed = httpx.Response(200, content=bytes(data)).json()
    hidden = _hidden_error(parsed)
    if hidden:
        detail = error_detail(bytes(data)) if hidden in DIAGNOSTIC_STATUSES else ""
        return hidden, None, "", detail
    return response.status_code, parsed, "", ""


async def complete(row, model: str, prompt: str, key: str,
                   transport: httpx.AsyncBaseTransport | None = None,
                   on_attempt=None) -> usage.Completion:
    """`on_attempt()` is called before every real HTTP request and returns False if the
    provider's request limit leaves no slot. A retry then stops as an ordinary outage.

    The returned text carries `.usage`, timed over the successful request only.
    """
    url, headers, body = _request(row, model, prompt, key)
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT,
                                 trust_env=False) as client:
        for attempt in range(1, ATTEMPTS + 1):
            wait = BACKOFF_SECONDS * 2 ** (attempt - 1)
            try:
                if on_attempt and on_attempt() is False:
                    if attempt == 1:
                        raise ProviderBusy
                    break
                started = time.monotonic()
                status, data, retry_after, detail = await _once(client, url, headers, body)
                if data is not None:
                    elapsed = time.monotonic() - started
                    text, truncated = _text(row["kind"], data)
                    return usage.Completion(
                        text, usage.from_cloud(row["kind"], data, elapsed), truncated)
                if status == 429:  # A retry storm starts here: let the runner back off.
                    raise ProviderRateLimited(float(retry_after) if retry_after.isdigit() else None)
                if status < 500 and status != 408:  # 408: the model took too long.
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
