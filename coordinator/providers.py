"""Cloud LLM provider registry: validation, key encryption, storage and a key check."""

import ipaddress
import json
import time
import uuid
from enum import StrEnum
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from .names import Roles


class Kind(StrEnum):
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    OPENAI_COMPAT = "openai_compat"


DEFAULT_URLS = {
    Kind.GEMINI: "https://generativelanguage.googleapis.com/v1beta",
    Kind.GROQ: "https://api.groq.com/openai/v1",
    Kind.OPENROUTER: "https://openrouter.ai/api/v1",
}
Daily = Annotated[int | None, Field(ge=0, le=1_000_000_000)]
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


class MasterKeyError(Exception):
    """COORDINATOR_MASTER_KEY is missing or wrong (HTTP 503)."""


class ProviderConflict(ValueError):
    """A request that cannot be applied safely (HTTP 422)."""


def _fernet(master_key: str | None) -> Fernet:
    # Never generate a key here: stored secrets would be lost on restart.
    if not master_key:
        raise MasterKeyError("COORDINATOR_MASTER_KEY is not set")
    try:
        return Fernet(master_key.encode())
    except ValueError:
        raise MasterKeyError("COORDINATOR_MASTER_KEY is not a valid Fernet key") from None


def require_master_key(master_key: str | None) -> None:
    _fernet(master_key)


def decrypt_key(master_key: str | None, token: str) -> str:
    try:
        return _fernet(master_key).decrypt(token.encode()).decode()
    except InvalidToken:
        raise MasterKeyError(
            "stored key cannot be decrypted; was COORDINATOR_MASTER_KEY changed?") from None


def check_url(url: str) -> str:
    """https anywhere; http only on this machine, a private LAN or Tailscale."""
    parts = urlsplit(url)
    if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
        raise ValueError("base_url needs a host and no credentials, query or fragment")
    if parts.scheme == "http":
        try:
            address = ipaddress.ip_address(parts.hostname)
            local = address.is_private or address in _TAILSCALE
        except ValueError:
            local = parts.hostname == "localhost"
        if not local:
            raise ValueError("base_url must use https")
    elif parts.scheme != "https":
        raise ValueError("base_url must use https")
    return url.rstrip("/")


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("base_url", check_fields=False)
    @classmethod
    def _url(cls, value):
        return None if value is None else check_url(value)

    @field_validator("api_key", check_fields=False)
    @classmethod
    def _key(cls, value):
        # It goes into an HTTP header. The message must not repeat the value.
        secret = "" if value is None else value.get_secret_value()
        if value is not None and not (8 <= len(secret) <= 500 and secret.isascii()
                                      and secret.isprintable() and " " not in secret):
            raise ValueError("api_key must be 8-500 printable characters without spaces")
        return value


def is_free_model(model: str) -> bool:
    """OpenRouter's no-cost models: ':free' variants and the openrouter/free router."""
    return model.endswith(":free") or model == "openrouter/free"


def check_free_only(free_only, kind, model: str) -> None:
    """Raise unless the provider/model pair respects the free_only policy."""
    if not free_only:
        return
    if kind != Kind.OPENROUTER:
        raise ProviderConflict("free_only applies to openrouter providers only")
    if not is_free_model(model):
        raise ProviderConflict(
            "free_only provider: model must end in ':free' or be 'openrouter/free'")


class ProviderCreate(_Fields):
    label: str = Field(min_length=1, max_length=80)
    kind: Kind
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str = Field(max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    # Optional: a provider may be keyless until PUT /providers/{id}/config gives it a
    # runtime (in-memory) key, so no key is ever stored.
    api_key: SecretStr | None = None
    allowed_roles: Roles = Field(default_factory=list)
    enabled: bool = True
    free_only: bool = False  # openrouter: refuse any model that is not free
    rpm: int | None = Field(default=None, ge=1, le=600)  # None: the per-kind default.
    daily_requests: Daily = None  # In 24 hours (allowance.py). None or 0: no limit.
    daily_tokens: Daily = None


class ProviderUpdate(_Fields):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str | None = Field(
        default=None, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    api_key: SecretStr | None = None
    allowed_roles: Roles | None = None
    enabled: bool | None = None
    free_only: bool | None = None
    rpm: int | None = Field(default=None, ge=1, le=600)  # Cannot be reset to null.
    daily_requests: Daily = None  # 0 takes the limit away.
    daily_tokens: Daily = None


class Provider(BaseModel):
    """The only shape ever returned: it has no field that could hold the key."""

    provider_id: str
    label: str
    kind: Kind
    base_url: str
    default_model: str
    key_hint: str
    allowed_roles: list[str]
    enabled: bool
    free_only: bool = False
    rpm: int | None = None
    daily_requests: int | None = None
    daily_tokens: int | None = None
    created_at: float
    updated_at: float


class TestResult(BaseModel):
    ok: bool
    status_code: int | None = None
    detail: str


class ProviderDeleted(BaseModel):
    """What a delete did to the credentials. Never carries a key or a hint."""

    deleted: bool = True
    runtime_key_cleared: bool   # A RAM-only key existed and was dropped.
    stored_key_deleted: bool    # An encrypted key was in the removed row.
    env_backed_unchanged: bool  # The env default (systemd) still exists and returns on restart.


def public(row) -> Provider:
    return Provider(**{**dict(row), "allowed_roles": json.loads(row["allowed_roles"])})


def get_row(conn, provider_id: str):
    return conn.execute("SELECT * FROM providers WHERE provider_id = ?",
                        (provider_id,)).fetchone()


def list_all(conn) -> list[Provider]:
    return [public(r) for r in conn.execute("SELECT * FROM providers ORDER BY created_at")]


def _secret_columns(master_key: str | None, secret: SecretStr) -> dict:
    plain = secret.get_secret_value()
    return {"api_key_enc": _fernet(master_key).encrypt(plain.encode()).decode(),
            "key_hint": plain[-4:]}


def create(conn, master_key: str | None, body: ProviderCreate) -> Provider:
    url = body.base_url or DEFAULT_URLS.get(body.kind)
    if url is None:
        raise ProviderConflict("openai_compat needs a base_url")
    check_free_only(body.free_only, body.kind, body.default_model)
    now = time.time()
    values = {"provider_id": uuid.uuid4().hex, "label": body.label, "kind": body.kind,
              "base_url": url, "default_model": body.default_model,
              **(_secret_columns(master_key, body.api_key) if body.api_key
                 else {"api_key_enc": "", "key_hint": ""}),
              "allowed_roles": json.dumps(body.allowed_roles), "enabled": body.enabled,
              "free_only": body.free_only, "rpm": body.rpm,
              "daily_requests": body.daily_requests or None, "daily_tokens": body.daily_tokens or None,
              "created_at": now, "updated_at": now}
    conn.execute(f"INSERT INTO providers ({', '.join(values)}) "
                 f"VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
    return public(get_row(conn, values["provider_id"]))


def update(conn, master_key: str | None, row, body: ProviderUpdate) -> Provider:
    changes = body.model_dump(exclude_unset=True, exclude={"api_key"})
    if any(value is None for value in changes.values()):
        raise ProviderConflict("fields cannot be set to null")
    if changes.get("base_url", row["base_url"]) != row["base_url"] and body.api_key is None:
        # Otherwise the stored key could be sent to a host it was never meant for.
        raise ProviderConflict("changing base_url requires sending api_key again")
    check_free_only(changes.get("free_only", bool(row["free_only"])), row["kind"],
                    changes.get("default_model", row["default_model"]))
    if "allowed_roles" in changes:
        changes["allowed_roles"] = json.dumps(changes["allowed_roles"])
    if body.api_key is not None:
        changes |= _secret_columns(master_key, body.api_key)
    changes |= {name: changes[name] or None for name in ("daily_requests", "daily_tokens") if name in changes}
    changes["updated_at"] = time.time()
    # Column names come from the model above, never from the request.
    conn.execute(f"UPDATE providers SET {', '.join(f'{k} = ?' for k in changes)} "
                 "WHERE provider_id = ?", (*changes.values(), row["provider_id"]))
    return public(get_row(conn, row["provider_id"]))


def check_key(row, key: str, transport: httpx.BaseTransport | None = None) -> TestResult:
    """List models: proves the key works without spending any tokens.

    The provider's response body is never passed on, as it may quote the key.
    """
    header = ({"x-goog-api-key": key} if row["kind"] == Kind.GEMINI
              else {"Authorization": f"Bearer {key}"})
    try:
        with httpx.Client(transport=transport, timeout=10, trust_env=False) as client:
            response = client.get(f"{row['base_url']}/models", headers=header)
    except httpx.HTTPError as exc:
        return TestResult(ok=False, detail=f"request failed: {type(exc).__name__}")
    return TestResult(ok=response.is_success, status_code=response.status_code,
                      detail="key accepted" if response.is_success else "provider refused")
