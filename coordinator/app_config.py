"""Saved settings that are safe to show in a browser (table app_config).

Only the fields of `Settings` exist, and none can hold a key, a token, a URL or a command.
Secrets stay in the environment, the encrypted provider rows or memory (runtime_keys.py).
Checking that a model list is usable needs the provider table, so routes/config.py does it.
"""

import json
import time
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .gate_models import FixedCheck
from .role_models import Choices, PlanRole, RunRole, TurnRole

CHECK_NAMES: tuple[str, ...] = FixedCheck.__args__


def _unique(names: list) -> list:
    if len(set(names)) != len(names):
        raise ValueError("each check may appear once")
    return names


Checks = Annotated[list[FixedCheck], Field(max_length=len(CHECK_NAMES)), AfterValidator(_unique)]
Rounds = Annotated[int, Field(ge=1, le=11)]
Hold = Annotated[float, Field(ge=5, le=300, allow_inf_nan=False)]
Decay = Annotated[float, Field(ge=1, le=300, allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Display(_Strict):
    """How much the dashboard's lists show at first. Never deletes anything, and the lists always
    show what needs the operator, whatever stands here (run_lists.py)."""

    note_days: Annotated[int, Field(ge=1, le=365)] = 7     # Read notifications.
    note_count: Annotated[int, Field(ge=5, le=200)] = 20
    run_days: Annotated[int, Field(ge=1, le=365)] = 14     # Finished runs.
    run_count: Annotated[int, Field(ge=1, le=200)] = 10
    job_count: Annotated[int, Field(ge=1, le=100)] = 5     # Publish requests.
    node_days: Annotated[int, Field(ge=1, le=365)] = 7     # PCs under Nodes.
    stage_hours: Annotated[int, Field(ge=1, le=720)] = 24  # PCs on the Stage.
    stale_days: Annotated[int, Field(ge=1, le=365)] = 3    # Runs without activity.


class Settings(_Strict):
    # Ordered models per role. planner writes schematics, critic argues with them.
    role_models: dict[RunRole | PlanRole, Choices] = Field(default_factory=dict)
    take_turns: list[TurnRole] = Field(default_factory=list, max_length=2)
    default_max_rounds: Rounds | None = None  # Used by repo runs that do not say.
    allowed_checks: Checks = Field(default_factory=lambda: list(CHECK_NAMES), min_length=1)
    default_checks: Checks = Field(default_factory=list)  # For parts that propose none.
    dot_hold_seconds: Hold = 30    # Stored for the Stage's dot cloud; it does not read them yet.
    dot_decay_seconds: Decay = 20
    display: Display = Field(default_factory=Display)

    @model_validator(mode="after")
    def _defaults_are_allowed(self):
        if not set(self.default_checks) <= set(self.allowed_checks):
            raise ValueError("default_checks must all be in allowed_checks")
        return self


class SettingsUpdate(_Strict):
    """Sent fields change, also inside display. In role_models a sent role is replaced; an empty
    list clears it."""

    role_models: dict[RunRole | PlanRole, Choices | Annotated[list, Field(max_length=0)]] \
        | None = None
    take_turns: list[TurnRole] | None = Field(default=None, max_length=2)
    default_max_rounds: Rounds | None = None  # null: no default.
    allowed_checks: Checks | None = None
    default_checks: Checks | None = None
    dot_hold_seconds: Hold | None = None
    dot_decay_seconds: Decay | None = None
    display: Display | None = None


def load(conn) -> Settings:
    rows = conn.execute("SELECT name, value FROM app_config").fetchall()
    known = {r["name"]: json.loads(r["value"]) for r in rows if r["name"] in Settings.model_fields}
    return Settings(**known)


def allowed_checks(conn) -> list[str]:
    return load(conn).allowed_checks


def merged(current: Settings, body: SettingsUpdate) -> Settings:
    """The settings after an update, fully validated. ValueError if they do not fit together."""
    changes = body.model_dump(exclude_unset=True)
    for name, value in list(changes.items()):
        if value is None and name != "default_max_rounds":
            del changes[name]
    if "role_models" in changes:
        roles = {**current.model_dump()["role_models"], **changes["role_models"]}
        changes["role_models"] = {role: choices for role, choices in roles.items() if choices}
    if "display" in changes:
        changes["display"] = {**current.model_dump()["display"], **changes["display"]}
    return Settings(**{**current.model_dump(), **changes})


def save(conn, settings: Settings) -> None:
    now = time.time()
    for name, value in settings.model_dump(mode="json").items():
        conn.execute("INSERT INTO app_config (name, value, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET value = excluded.value, "
                     "updated_at = excluded.updated_at WHERE value != excluded.value",
                     (name, json.dumps(value), now))
