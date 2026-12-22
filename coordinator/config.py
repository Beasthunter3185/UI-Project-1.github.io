"""Environment configuration. Secrets are excluded from repr so they are never logged."""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    worker_auth_token: str | None = field(repr=False)  # Shared by PCs that were not paired.
    dashboard_auth_token: str = field(repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    groq_api_key: str | None = field(default=None, repr=False)
    openrouter_api_key: str | None = field(default=None, repr=False)
    master_key: str | None = field(default=None, repr=False)  # Encrypts provider keys.
    pool_planner_slots: int = 1      # Concurrent planner leases across all runs.
    pool_contrarian_slots: int = 2   # Concurrent contrarian leases across all runs.
    publisher_auth_token: str | None = field(default=None, repr=False)  # Off when unset.
    host: str = "127.0.0.1"
    port: int = 8000


def _required_token(name: str) -> str:
    token = os.environ.get(name, "").strip()
    if not token:
        # Fail closed: without a token the endpoints it guards would be unprotected.
        raise RuntimeError(f"{name} must be set before starting the coordinator")
    return token


def load_settings() -> Settings:
    worker = _required_token("WORKER_AUTH_TOKEN")
    dashboard = _required_token("DASHBOARD_AUTH_TOKEN")
    if worker == "off":  # Every PC has its own token (enroll.py), so the shared one is closed.
        worker = None
    if worker == dashboard:
        # A shared value would give every worker operator rights.
        raise RuntimeError("WORKER_AUTH_TOKEN and DASHBOARD_AUTH_TOKEN must differ")
    publisher = os.environ.get("PUBLISHER_AUTH_TOKEN", "").strip() or None
    if publisher and publisher in (worker, dashboard):
        raise RuntimeError("PUBLISHER_AUTH_TOKEN must differ from the other two tokens")
    return Settings(
        publisher_auth_token=publisher,
        worker_auth_token=worker,
        dashboard_auth_token=dashboard,
        gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
        groq_api_key=os.environ.get("GROQ_API_KEY") or None,
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY") or None,
        master_key=os.environ.get("COORDINATOR_MASTER_KEY", "").strip() or None,
        pool_planner_slots=max(1, int(os.environ.get("POOL_PLANNER_SLOTS") or 1)),
        pool_contrarian_slots=max(1, int(os.environ.get("POOL_CONTRARIAN_SLOTS") or 2)),
        host=os.environ.get("COORDINATOR_HOST") or "127.0.0.1",
        port=int(os.environ.get("COORDINATOR_PORT") or 8000),
    )
