"""One chat completion from a cloud provider, with bounded retries.

Errors carry only a status code or exception type: provider bodies can quote keys.
"""

import asyncio

import httpx

from .providers import Kind

ATTEMPTS = 3
BACKOFF_SECONDS = 1.0
MAX_WAIT_SECONDS = 30.0
TIMEOUT = httpx.Timeout(120, connect=10)
MAX_TOKENS = 4096  # Bounds what one task can spend.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class ProviderUnavailable(Exception):
    """Rate limit, server error, timeout or connection trouble. Worth retrying later."""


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


async def _once(client: httpx.AsyncClient, url: str, headers: dict, body: dict):
    """Return (status, parsed JSON or None, Retry-After), capping the size read."""
    async with client.stream("POST", url, headers=headers, json=body) as response:
        if not response.is_success:
            return response.status_code, None, response.headers.get("retry-after", "")
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data += chunk
            if len(data) > MAX_RESPONSE_BYTES:
                raise ProviderRejected("response exceeds the size limit")
    return response.status_code, httpx.Response(200, content=bytes(data)).json(), ""


async def complete(row, model: str, prompt: str, key: str,
                   transport: httpx.AsyncBaseTransport | None = None) -> str:
    url, headers, body = _request(row, model, prompt, key)
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT,
                                 trust_env=False) as client:
        for attempt in range(1, ATTEMPTS + 1):
            wait = BACKOFF_SECONDS * 2 ** (attempt - 1)
            try:
                status, data, retry_after = await _once(client, url, headers, body)
                if data is not None:
                    return _text(row["kind"], data)
                if status != 429 and status < 500:
                    raise ProviderRejected(f"provider returned HTTP {status}")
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
