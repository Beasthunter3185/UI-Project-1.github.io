"""Decides whether a task runs on a local worker or a cloud provider.

Only provider_id, kind, model and backend are copied onto tasks and runs.
"""

import json
import re

from . import db, limits, providers, runtime_keys
from .role_models import is_cloud_model

LOCAL = "ollama"
# Internal node that holds the leases of cloud tasks. Workers may not use this ID.
CLOUD_NODE = "coordinator-cloud"
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")  # Goes into a URL for Gemini.


def role_allowed(row, role: str | None) -> bool:
    allowed = json.loads(row["allowed_roles"])
    return not allowed or role in allowed


def _find(conn, provider_id: str | None, backend: str | None, role, check_role: bool):
    """The targeted provider row, or None for local Ollama."""
    if provider_id == LOCAL or (provider_id is None and backend in (None, LOCAL)):
        if backend not in (None, LOCAL):
            raise providers.ProviderConflict("provider_id and preferred_backend disagree")
        return None
    if provider_id is not None:
        row = providers.get_row(conn, provider_id)
        if row is None:
            raise providers.ProviderConflict("unknown provider_id")
        if backend not in (None, row["kind"]):
            raise providers.ProviderConflict("provider_id and preferred_backend disagree")
    else:
        rows = conn.execute("SELECT * FROM providers WHERE kind = ? AND enabled = 1 "
                            "ORDER BY created_at", (backend,)).fetchall()
        row = next((r for r in rows if not check_role or role_allowed(r, role)), None)
        if row is None:
            raise providers.ProviderConflict(f"no enabled {backend} provider for this role")
    if not row["enabled"]:
        raise providers.ProviderConflict("provider is disabled")
    if check_role and not role_allowed(row, role):
        raise providers.ProviderConflict("role is not in the provider's allowed_roles")
    return row


def resolve(conn, provider_id: str | None, backend: str | None, role: str | None = None,
            model: str | None = None, run_id: str | None = None,
            check_role: bool = True) -> dict:
    """Routing columns for a new task or run. A task inherits its run's provider."""
    if provider_id is None and backend is None and run_id is not None:
        run = db.run_row(conn, run_id)
        provider_id = run["provider_id"] if run else None
    row = _find(conn, provider_id, backend, role, check_role)
    if row is None:
        if is_cloud_model(model):  # The PC would pass the prompt on to someone else's server.
            raise providers.ProviderConflict(
                "Ollama's -cloud models run on Ollama's servers, not on the PC")
        return {"provider_id": None, "kind": None, "model": model, "backend": LOCAL}
    model = model or runtime_keys.effective(row)["default_model"]
    if not _MODEL.fullmatch(model) or ".." in model:
        raise providers.ProviderConflict("invalid model name")
    providers.check_free_only(row["free_only"], row["kind"], model)  # Creation-time check.
    return {"provider_id": row["provider_id"], "kind": row["kind"], "model": model,
            "backend": row["kind"]}


def next_cloud_task(conn, now: float, skip_providers=()):
    """Oldest queued cloud task whose provider is still allowed to run it.

    A disabled or deleted provider, or a removed role, holds the task in the queue. So does
    a full role pool, and a provider in `skip_providers` (cooling down or at its rpm).
    """
    skipped = f"AND t.provider_id NOT IN ({','.join('?' * len(skip_providers))}) " \
        if skip_providers else ""
    return conn.execute(
        "SELECT t.task_id FROM tasks t JOIN providers p ON p.provider_id = t.provider_id "
        "LEFT JOIN runs r ON r.run_id = t.run_id WHERE t.status = 'queued' "
        "AND p.enabled = 1 AND IFNULL(r.stage, '') != 'BLOCKED' AND r.removed_at IS NULL "
        "AND IFNULL(t.not_before, 0) <= ? AND (json_array_length(p.allowed_roles) = 0 "
        "OR t.role IN (SELECT value FROM json_each(p.allowed_roles))) "
        f"AND NOT ({db.REVIEW_WAITS}) AND NOT {limits.pool_full_sql('t')} {skipped}"
        "ORDER BY t.created_at LIMIT 1", (now, *skip_providers)).fetchone()
