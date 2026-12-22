"""Settings the dashboard may show and change (GET/PATCH /config). Dashboard token only.

Editable settings, read-only facts and provider names are kept apart, and no key, hint or
URL is ever part of the answer.
"""

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ValidationError

from .. import app_config, hierarchy, limits, providers, runtime_keys, schematic_local
from ..app_config import Settings, SettingsUpdate
from ..migrate import SCHEMA_VERSION
from ..role_models import LOCAL, MAX_CHOICES, dump
from .common import DASHBOARD, tx

router = APIRouter(prefix="/config", dependencies=DASHBOARD)
PLAN_ROLES = ("planner", "critic")


class ProviderFacts(BaseModel):
    provider_id: str
    label: str
    kind: str
    enabled: bool
    free_only: bool
    default_model: str
    key_source: str  # runtime, stored, env or none. Never the key.


class ConfigView(BaseModel):
    settings: Settings
    facts: dict[str, Any]  # Set elsewhere; shown so the screen can say where.
    providers: list[ProviderFacts]
    warnings: list[str]    # Saved list entries that could not be used right now.


def _facts() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "known_checks": list(app_config.CHECK_NAMES),
        "max_models_per_role": MAX_CHOICES,
        "pools": dict(limits.POOL_CAPS),
        "capabilities": {
            "cloud_planning": "needs a planner model list",
            "local_planning": "an ollama entry in the planner list; the PC must be online, "
                              "switched on and approved for the planner role",
            "file_scope": "enforced in repo runs: a change outside a part's files fails the "
                          "attempt; advice only without a repo",
            "model_lists": "a task moves down its list when a model cannot answer"},
        "set_on_the_pc": ["WORKER_ALLOW_CHECKS=1 (runs checks; off by default)",
                          "WORKER_REPOS_ROOT", "worktree clean-up (after every attempt)"],
        "set_on_the_server": ["provider API keys", "COORDINATOR_MASTER_KEY",
                              "POOL_PLANNER_SLOTS", "POOL_CONTRARIAN_SLOTS"]}


def _check_models(conn, models: dict) -> None:
    for role in PLAN_ROLES:
        for choice in models.get(role, []):
            if choice["provider_id"] == LOCAL:
                schematic_local.check_model(choice)
    hierarchy.validate(conn, models)


def _warnings(conn, models: dict) -> list[str]:
    found = []
    for role, choices in models.items():
        for choice in choices:
            try:
                hierarchy.validate(conn, {role: [choice]})
                row = providers.get_row(conn, choice["provider_id"])
                if row is not None and runtime_keys.source(row) == "none":
                    found.append(f"{role}: {row['label']} has no API key")
            except providers.ProviderConflict as exc:
                found.append(str(exc).replace(" model 1:", ":", 1))
    return found


def _view(conn) -> ConfigView:
    settings = app_config.load(conn)
    rows = conn.execute("SELECT * FROM providers ORDER BY created_at").fetchall()
    return ConfigView(
        settings=settings, facts=_facts(), warnings=_warnings(conn, dump(settings.role_models)),
        providers=[ProviderFacts(**{**runtime_keys.effective(r),
                                    "key_source": runtime_keys.source(r)}) for r in rows])


@router.get("", response_model=ConfigView, response_model_exclude_none=False)
def read_config(request: Request):
    with tx(request) as conn:
        return _view(conn)


@router.patch("", response_model=ConfigView)
def update_config(body: SettingsUpdate, request: Request):
    """Only the fields sent change. Model lists that were sent are checked before saving."""
    with tx(request) as conn:
        try:
            settings = app_config.merged(app_config.load(conn), body)
        except ValidationError as exc:
            raise providers.ProviderConflict(exc.errors()[0]["msg"]) from None
        if body.role_models:
            _check_models(conn, {role: choices for role, choices in dump(
                settings.role_models).items() if role in body.role_models})
        app_config.save(conn, settings)
        return _view(conn)
