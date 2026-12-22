"""Runtime provider credentials, held in this process's memory only.

PUT /providers/{id}/config puts a key (and optionally base_url / default_model) here;
nothing is written to the database, the runs directory, a file or the environment, and
it is gone when the coordinator restarts. A runtime key beats the encrypted key stored
with the provider, which beats an env default (GEMINI_API_KEY / GROQ_API_KEY).
Every key seen here is also registered for log redaction.
"""

import logging
import re
import threading
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

from . import providers
from .providers import MasterKeyError, ProviderConflict, _Fields


class NoKeyError(MasterKeyError):
    """The provider has no usable key anywhere (the cloud runner holds the task)."""


class ConfigUpdate(_Fields):
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str | None = Field(
        default=None, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    api_key: SecretStr | None = None  # Write-only: no response ever carries it.


class ProviderConfig(BaseModel):
    """Safe to return: no key, no hint, no preview."""

    provider_id: str
    kind: str
    base_url: str
    default_model: str
    configured: bool
    source: Literal["runtime", "stored", "env", "none"]
    runtime_override: bool


_lock = threading.Lock()
_store: dict[str, dict] = {}  # provider_id -> base_url / default_model / api_key
_env: dict[str, str] = {}  # provider kind -> key from the environment
_secrets: set[str] = set()  # Everything that must never appear in a log line.


def reset(env_keys: dict[str, str | None]) -> None:
    """Called by create_app, so an app never inherits another app's credentials."""
    with _lock:
        _store.clear(), _env.clear(), _secrets.clear()
        for kind, key in env_keys.items():
            if key:
                _env[kind] = key
                _secrets.add(key)


def _runtime_key(row) -> str | None:
    return (_store.get(row["provider_id"]) or {}).get("api_key")


def effective(row) -> dict:
    """The provider row with runtime overrides applied (what the runner calls)."""
    values, entry = dict(row), _store.get(row["provider_id"]) or {}
    # A runtime base_url only travels with the runtime key it was given with, so a
    # stored or env key is never sent to a host it was not meant for.
    if entry.get("base_url") and entry.get("api_key"):
        values["base_url"] = entry["base_url"]
    if entry.get("default_model"):
        values["default_model"] = entry["default_model"]
    return values


def key_state(row) -> dict[str, bool]:
    """Which credentials a row holds right now, for the delete response."""
    return {"runtime_key_cleared": bool(_runtime_key(row)),
            "stored_key_deleted": bool(row["api_key_enc"]),
            "env_backed_unchanged": row["kind"] in _env}


def source(row) -> str:
    if _runtime_key(row):
        return "runtime"
    if row["api_key_enc"]:
        return "stored"
    return "env" if row["kind"] in _env else "none"


def view(row) -> ProviderConfig:
    values, found = effective(row), source(row)
    return ProviderConfig(
        provider_id=row["provider_id"], kind=row["kind"], base_url=values["base_url"],
        default_model=values["default_model"], configured=found != "none", source=found,
        runtime_override=row["provider_id"] in _store)


def apply(row, body: ConfigUpdate) -> None:
    changes = body.model_dump(exclude_unset=True, exclude={"api_key"})
    if any(value is None for value in changes.values()):
        raise ProviderConflict("fields cannot be set to null")
    if changes.get("base_url", effective(row)["base_url"]) != effective(row)["base_url"] \
            and body.api_key is None:
        raise ProviderConflict("changing base_url requires sending api_key again")
    if "default_model" in changes:
        providers.check_free_only(row["free_only"], row["kind"], changes["default_model"])
    with _lock:
        entry = _store.setdefault(row["provider_id"], {})
        entry.update(changes)
        if body.api_key is not None:
            entry["api_key"] = body.api_key.get_secret_value()
            _secrets.add(entry["api_key"])


def clear(provider_id: str, keep_defaults: bool = True) -> None:
    """Idempotent. Drops the runtime key; optionally keeps base_url / default_model."""
    with _lock:
        entry = _store.get(provider_id)
        if entry is None:
            return
        if keep_defaults and (entry.get("base_url") or entry.get("default_model")):
            entry.pop("api_key", None)
        else:
            del _store[provider_id]


def resolve_key(row, master_key: str | None) -> str:
    key = _runtime_key(row)
    if key:
        return key
    if row["api_key_enc"]:
        key = providers.decrypt_key(master_key, row["api_key_enc"])
    else:
        key = _env.get(row["kind"])
    if not key:
        raise NoKeyError("no API key is configured for this provider")
    _secrets.add(key)
    return key


def any_keys() -> bool:
    return bool(_env) or any(e.get("api_key") for e in _store.values())


def require_usable(conn, provider_id: str | None, master_key: str | None) -> None:
    """Creation-time check for a cloud task: some key must be usable without surprises."""
    row = providers.get_row(conn, provider_id) if provider_id else None
    if row is None or _runtime_key(row) or row["kind"] in _env and not row["api_key_enc"]:
        return
    if not row["api_key_enc"]:
        raise ProviderConflict("provider has no API key configured")
    providers.require_master_key(master_key)


# --- log redaction --------------------------------------------------------

_HEADER = re.compile(r"(?i)(bearer\s+|x-goog-api-key['\"]?\s*[:=]\s*['\"]?"
                     r"|api[_-]?key['\"]?\s*[:=]\s*['\"]?)[^\s'\",;]+")


# Key shapes seen in upstream error text even when we never registered that key.
_TOKEN = re.compile(r"AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z]{16,}|sk-[0-9A-Za-z_-]{12,}"
                    r"|gh[pousr]_[0-9A-Za-z]{16,}|github_pat_\w+")


def redact(text: str) -> str:
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    return _TOKEN.sub("[redacted]", _HEADER.sub(r"\1[redacted]", text))


def snippet(text: str, limit: int = 200) -> str:
    """Redacted, single-line, truncated: safe for a log line or a task's failure reason."""
    clean = " ".join(redact(text).split())
    clean = "".join(ch for ch in clean if ch.isprintable())
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


_installed = False


def install_log_redaction() -> None:
    """Scrub keys and auth headers from every log record, whichever logger made it."""
    global _installed
    if _installed:
        return
    _installed, previous = True, logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:
            return record
        clean = redact(message)
        if clean != message:
            record.msg, record.args = clean, ()
        return record

    logging.setLogRecordFactory(factory)
