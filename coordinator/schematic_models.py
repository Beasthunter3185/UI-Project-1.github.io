"""Schemas of a schematic: a plan discussed and edited before any task exists."""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from .gate_models import CheckName, StopHookPolicy
from .loop_schema import Brief, LoopSchema, SubLoop
from .names import BranchName, RelativeFile
from .role_models import RunModels, TurnRole

Mode = Literal["chat", "draft", "critique"]
Line = Annotated[str, StringConstraints(min_length=1, max_length=300)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(_Strict):
    """One piece of the plan. It becomes one sub-loop."""

    id: str
    # Name of the repo it changes. Needed only when the plan has several (sources.py).
    source: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")] | None = None
    goal: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    files: list[RelativeFile] = Field(default_factory=list, max_length=40)
    invariants: list[Line] = Field(default_factory=list, max_length=20)
    risks: list[Line] = Field(default_factory=list, max_length=20)
    checks: list[CheckName] = Field(default_factory=list, max_length=4)
    depends_on: list[str] = Field(default_factory=list, max_length=19)
    roles: list[Literal["developer", "tester", "contrarian"]] = Field(
        default_factory=lambda: ["developer", "tester", "contrarian"], min_length=1, max_length=3)
    role_models: RunModels = Field(default_factory=dict)  # Set by the operator only.
    fixes_bug: bool = False  # A new test must show the bug first (bug_proof.py).

    def sub_loop(self) -> SubLoop:
        brief = Brief(files=self.files, invariants=self.invariants, risks=self.risks)
        return SubLoop(sub_loop_id=self.id, goal=self.goal, roles=self.roles,
                       depends_on=self.depends_on, fixes_bug=self.fixes_bug, role_models=self.role_models,
                       brief=brief if brief != Brief() else None)


class Draft(_Strict):
    summary: str = Field(default="", max_length=2000)
    parts: list[Part] = Field(min_length=1, max_length=20)
    open_questions: list[Line] = Field(default_factory=list, max_length=20)
    # Question -> the answer the planner would take. Taking it writes it into the parts (plan-draft.js).
    suggested_answers: dict[Line, Line] = Field(default_factory=dict, max_length=20)

    def loop_schema(self, run_id: str) -> LoopSchema:
        return LoopSchema(run_id=run_id, requires_approval=True,
                          sub_loops=[p.sub_loop() for p in self.parts])

    @model_validator(mode="after")
    def _is_a_usable_plan(self):
        self.suggested_answers = {q: a for q, a in self.suggested_answers.items() if q in self.open_questions}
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


class Rename(_Strict):
    title: Title


class SourceAdd(_Strict):
    repo_id: str
    base_ref: BranchName | None = None  # Branch or commit; null: the repo's default branch.
    allow_cloud: bool = False  # As in SessionCreate, for this repo. Fixed once added.


class SourceUpdate(_Strict):
    base_ref: BranchName | None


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
    take_turns: list[TurnRole] | None = Field(default=None, max_length=2)  # None: the saved setting.
    # Repo sessions only. No policy: the checks the parts propose, else the saved defaults.
    base_ref: BranchName | None = None
    max_rounds: int | None = Field(default=None, ge=1, le=11)
    stop_hook_policy: StopHookPolicy | None = None


# --- responses ----------------------------------------------------------------

class Source(BaseModel):
    """A repo the plan is about."""

    repo_id: str
    name: str
    base_ref: str | None = None
    default_branch: str
    allow_cloud: bool
    allow_cloud_review: bool
    run_id: str | None = None
    run_status: str | None = None  # Of the plan its run holds: pending, approved or rejected.
    listing: Any = None  # repo_listing.Listing: its newest file listing.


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
    # Part -> role -> {provider_id, model, tokens_per_sec}. Does nothing until it is accepted.
    suggestions: Annotated[dict | None, BeforeValidator(
        lambda v: json.loads(v) if isinstance(v, str) else v)] = None
    looked: list[str] = Field(default_factory=list)  # What it looked at in the repo first.
    dropped_chars: int | None = None  # Oldest chat left out of the prompt; null: not known.
    created_at: float
    finished_at: float | None = None


class VersionLine(BaseModel):
    """A saved version of the plan, without its parts."""

    version: int
    author: Literal["operator", "planner"]
    created_at: float
    summary: str  # Its first 200 characters.
    parts: int


class DraftVersion(BaseModel):
    version: int
    author: str
    message_id: int | None = None  # The reply that wrote it; null: the operator, or before v17.
    created_at: float
    draft: Draft


class SessionDetail(Session):
    messages: list[Message] = Field(default_factory=list)
    draft: DraftVersion | None = None  # The latest one.
    sources: list[Source] = Field(default_factory=list)
    file_marks: dict[str, dict[str, str]] = Field(default_factory=dict)  # exists, new, unknown.


class TaskSpec(BaseModel):
    """What a part would become. Nothing is created until the plan is approved."""

    sub_loop_id: str
    topic: str
    prompt: str
    roles: list[str]
    depends_on: list[str]
    checks: list[str]
    fixes_bug: bool = False  # A task that writes only its test comes before this one.


class Frozen(Session):
    task_specs: list[TaskSpec] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class HandedOff(Session):
    sources: list[Source] = Field(default_factory=list)
    loop_schema_status: str  # Always "pending": the plan waits in Alerts.
