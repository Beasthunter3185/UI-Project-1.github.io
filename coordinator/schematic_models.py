"""Schemas of a schematic: a plan discussed and edited before any task exists."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from .gate_models import CheckName, StopHookPolicy
from .loop_schema import Brief, LoopSchema, SubLoop
from .names import BranchName, RelativeFile
from .role_models import RunModels

Mode = Literal["chat", "draft", "critique"]
Line = Annotated[str, StringConstraints(min_length=1, max_length=300)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(_Strict):
    """One piece of the plan. It becomes one sub-loop."""

    id: str
    goal: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    files: list[RelativeFile] = Field(default_factory=list, max_length=40)
    invariants: list[Line] = Field(default_factory=list, max_length=20)
    risks: list[Line] = Field(default_factory=list, max_length=20)
    checks: list[CheckName] = Field(default_factory=list, max_length=4)
    depends_on: list[str] = Field(default_factory=list, max_length=19)
    roles: list[Literal["developer", "tester", "contrarian"]] = Field(
        default_factory=lambda: ["developer", "tester", "contrarian"], min_length=1, max_length=3)
    role_models: RunModels = Field(default_factory=dict)  # Set by the operator only.

    def sub_loop(self) -> SubLoop:
        brief = Brief(files=self.files, invariants=self.invariants, risks=self.risks)
        return SubLoop(sub_loop_id=self.id, goal=self.goal, roles=self.roles,
                       depends_on=self.depends_on, role_models=self.role_models,
                       brief=brief if brief != Brief() else None)


class Draft(_Strict):
    summary: str = Field(default="", max_length=2000)
    parts: list[Part] = Field(min_length=1, max_length=20)
    open_questions: list[Line] = Field(default_factory=list, max_length=20)

    def loop_schema(self, run_id: str) -> LoopSchema:
        return LoopSchema(run_id=run_id, requires_approval=True,
                          sub_loops=[p.sub_loop() for p in self.parts])

    @model_validator(mode="after")
    def _is_a_usable_plan(self):
        self.loop_schema("00000000")  # Same rules as fan-out: ids, known dependencies, no cycle.
        if any("developer" not in p.roles for p in self.parts):
            raise ValueError("every part needs the developer role")
        return self


# --- requests -----------------------------------------------------------------

class SessionCreate(_Strict):
    title: Title
    repo_id: str | None = None
    # Lets a cloud model see this chat although the repo does not allow cloud reviewers.
    allow_cloud: bool = False


class MessageCreate(_Strict):
    content: str = Field(min_length=1, max_length=8000)


class DraftSave(_Strict):
    base_version: int = Field(ge=0)  # The version that was edited; 0 for the first draft.
    draft: Draft


class Generate(_Strict):
    mode: Mode = "chat"


class Freeze(_Strict):
    version: int = Field(ge=1)
    accept_open_questions: bool = False


class HandOff(_Strict):
    max_retries: int = Field(default=2, ge=0, le=10)
    role_models: RunModels = Field(default_factory=dict)  # Else the saved lists, else local.
    # Repo sessions only. No policy: the checks the parts propose, else the saved defaults.
    base_ref: BranchName | None = None
    max_rounds: int | None = Field(default=None, ge=1, le=11)
    stop_hook_policy: StopHookPolicy | None = None


# --- responses ----------------------------------------------------------------

class Session(BaseModel):
    session_id: str
    title: str
    repo_id: str | None = None
    allow_cloud: bool
    status: Literal["open", "frozen", "handed_off", "archived"]
    latest_version: int = 0  # 0: no draft yet.
    frozen_version: int | None = None
    run_id: str | None = None
    created_at: float
    updated_at: float


class Fallback(BaseModel):
    """A list entry that did not answer, and why the next one was asked."""

    provider_id: str
    model: str | None = None
    reason: str


class Message(BaseModel):
    message_id: int
    role: str
    mode: str
    content: str
    status: Literal["pending", "done", "failed"]
    reason: str = ""
    provider_id: str | None = None  # Who answered; "ollama" is the PC named in node_id.
    model: str | None = None
    node_id: str | None = None
    fallbacks: Annotated[list[Fallback], BeforeValidator(
        lambda v: json.loads(v) if isinstance(v, str) else v)] = Field(default_factory=list)
    input_tokens: int | None = None   # null: not reported.
    output_tokens: int | None = None
    base_version: int = 0
    draft_version: int | None = None  # The version this reply wrote, if any.
    dropped_chars: int | None = None  # Oldest chat left out of the prompt; null: not known.
    created_at: float
    finished_at: float | None = None


class DraftVersion(BaseModel):
    version: int
    author: str
    message_id: int | None = None  # The reply that wrote it; null: the operator, or before v17.
    created_at: float
    draft: Draft


class SessionDetail(Session):
    messages: list[Message] = Field(default_factory=list)
    draft: DraftVersion | None = None  # The latest one.


class TaskSpec(BaseModel):
    """What a part would become. Nothing is created until the plan is approved."""

    sub_loop_id: str
    topic: str
    prompt: str
    roles: list[str]
    depends_on: list[str]
    checks: list[str]


class Frozen(Session):
    task_specs: list[TaskSpec] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class HandedOff(Session):
    loop_schema_status: str  # Always "pending": the plan waits in Alerts.
