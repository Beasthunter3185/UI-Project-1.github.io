"""Environment configuration. Secrets are excluded from repr so they are never logged."""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    node_auth_token: str = field(repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    groq_api_key: str | None = field(default=None, repr=False)
    host: str = "127.0.0.1"
    port: int = 8000


def load_settings() -> Settings:
    token = os.environ.get("NODE_AUTH_TOKEN", "").strip()
    if not token:
        # Fail closed: without a token every control endpoint would be unprotected.
        raise RuntimeError("NODE_AUTH_TOKEN must be set before starting the coordinator")
    return Settings(
        node_auth_token=token,
        gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
        groq_api_key=os.environ.get("GROQ_API_KEY") or None,
        host=os.environ.get("COORDINATOR_HOST") or "127.0.0.1",
        port=int(os.environ.get("COORDINATOR_PORT") or 8000),
    )
