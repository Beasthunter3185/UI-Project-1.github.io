"""Live model catalog for a provider, filtered to chat-capable models and cached.

The catalog call is the same read-only "list models" request `providers.check_key`
makes. Upstream error bodies are never returned; only a status code is.
"""

import re
import threading
import time

import httpx
from pydantic import BaseModel

from .providers import Kind, is_free_model

TTL_SECONDS = 300
MAX_PAGES = 5  # Gemini pages its list; bounds how much one refresh can fetch.
MAX_MODELS = 1000
DEFAULT_LIMIT = 200

# Whole-id word-ish matches: these ids are not usable for chat / review.
_GEMINI_SKIP = re.compile(r"embedding|imagen|veo|aqa|tts|live"
                          # Listed as generateContent, but refuse or misuse a plain text prompt.
                          r"|image|deep-research|computer-use|robotics|antigravity|lyria", re.I)
_GROQ_SKIP = re.compile(r"guard|moderation|whisper|tts|orpheus|embed", re.I)


class CatalogError(Exception):
    """The provider's catalog could not be read (HTTP 502). The message is safe to return."""


class ModelList(BaseModel):
    provider_id: str
    kind: str
    default_model: str
    models: list[str]
    cached: bool
    fetched_at: float
    warnings: list[str]


def _get(client: httpx.Client, url: str, headers: dict, params: dict | None = None) -> dict:
    try:
        response = client.get(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise CatalogError(f"catalog request failed: {type(exc).__name__}") from None
    if not response.is_success:
        raise CatalogError(f"provider returned HTTP {response.status_code} for its model list")
    try:
        data = response.json()
    except ValueError:
        raise CatalogError("provider model list was not JSON") from None
    if not isinstance(data, dict):
        raise CatalogError("unexpected model list shape")
    return data


def _gemini(client, base_url: str, key: str) -> list[str]:
    found, token = [], None
    for _ in range(MAX_PAGES):
        params = {"pageSize": 1000, **({"pageToken": token} if token else {})}
        data = _get(client, f"{base_url}/models", {"x-goog-api-key": key}, params)
        for item in data.get("models") or []:
            name = str(item.get("name", "")).removeprefix("models/")
            if name and "generateContent" in (item.get("supportedGenerationMethods") or []) \
                    and not _GEMINI_SKIP.search(name):
                found.append(name)
        token = data.get("nextPageToken")
        if not token:
            break
    return found


def _openai_style(client, base_url: str, key: str, skip: re.Pattern | None) -> list[str]:
    data = _get(client, f"{base_url}/models", {"Authorization": f"Bearer {key}"})
    found = []
    for item in data.get("data") or []:
        name = str(item.get("id", ""))
        if name and item.get("active") is not False and not (skip and skip.search(name)):
            found.append(name)
    return found


def _openrouter(client, base_url: str, key: str) -> list[str]:
    data = _get(client, f"{base_url}/models", {"Authorization": f"Bearer {key}"})
    found = []
    for item in data.get("data") or []:
        modalities = (item.get("architecture") or {}).get("output_modalities")
        # Older entries have no modality list; treat those as text.
        if item.get("id") and (modalities is None or "text" in modalities):
            found.append(str(item["id"]))
    return found


def fetch(row: dict, key: str, transport: httpx.BaseTransport | None = None) -> list[str]:
    """Filtered, sorted, de-duplicated model ids from the provider right now."""
    kind, base_url = row["kind"], row["base_url"]
    with httpx.Client(transport=transport, timeout=10, trust_env=False) as client:
        if kind == Kind.GEMINI:
            found = _gemini(client, base_url, key)
        elif kind == Kind.OPENROUTER:
            found = _openrouter(client, base_url, key)
        else:
            found = _openai_style(client, base_url, key,
                                  _GROQ_SKIP if kind == Kind.GROQ else None)
    return sorted(set(found))[:MAX_MODELS]


class Cache:
    """provider_id -> (fingerprint, fetched_at, models). One per app, in memory only."""

    def __init__(self, ttl: float = TTL_SECONDS):
        self.ttl, self._lock, self._entries = ttl, threading.Lock(), {}

    def get(self, provider_id: str, fingerprint, now: float, allow_stale: bool = False):
        with self._lock:
            entry = self._entries.get(provider_id)
        if entry is None or entry[0] != fingerprint:
            return None  # A different host or key source must not reuse the answer.
        return entry if allow_stale or now - entry[1] < self.ttl else None

    def put(self, provider_id: str, fingerprint, now: float, models: list[str]) -> None:
        with self._lock:
            self._entries[provider_id] = (fingerprint, now, models)


def _select(models: list[str], q: str | None, limit: int, free_only: bool = False) -> list[str]:
    if free_only:  # Only models the provider's policy would accept.
        models = [m for m in models if is_free_model(m)]
    if q:
        models = [m for m in models if q.lower() in m.lower()]
    return models[:limit]


def list_models(row: dict, key: str, source: str, cache: Cache, transport=None, *,
                refresh: bool = False, q: str | None = None,
                limit: int = DEFAULT_LIMIT) -> ModelList:
    """`row` is the effective provider row; `source` is where the key came from."""
    now, warnings = time.time(), []
    fingerprint = (row["base_url"], source)
    entry = None if refresh else cache.get(row["provider_id"], fingerprint, now)
    cached = entry is not None
    if entry is None:
        try:
            models = fetch(row, key, transport)
            entry = (fingerprint, now, models)
            cache.put(row["provider_id"], fingerprint, now, models)
        except CatalogError as exc:
            entry = cache.get(row["provider_id"], fingerprint, now, allow_stale=True)
            if entry is None:
                raise
            cached = True
            warnings.append(f"{exc}; showing the last successful list")
    models = entry[2]
    if not models:
        warnings.append("provider returned no chat-capable models")
    elif row["default_model"].removeprefix("models/") not in models:
        warnings.append(f"default_model '{row['default_model']}' is not in the live catalog;"
                        " it may have been retired")
    return ModelList(provider_id=row["provider_id"], kind=str(row["kind"]),
                     default_model=row["default_model"], models=_select(models, q, limit, bool(row.get("free_only"))),
                     cached=cached, fetched_at=entry[1], warnings=warnings)
