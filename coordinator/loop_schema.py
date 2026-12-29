"""Payload models and branch rules for loops, checkpoints and action items.

The coordinator only stores these as metadata. Git work (commits, branches) is done by
the worker on its own worktree; nothing here runs git or pushes. The contract is
written up in docs/loop-schema-and-checkpoints.md.
"""

import re
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .models import Stage, Verdict, WorkerNodeId
from .names import BranchName, CommitSha, RelativeFile
from .role_models import RunModels

SCHEMA_VERSION = 1
RunIdStr = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{8,64}$")]
def _no_revision_suffix(value: str) -> str:
    if re.search(r"-r\d+$", value):
        raise ValueError("sub_loop_id must not end in -r<number> (the collision suffix)")
    return value


SubLoopId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$"),
                      AfterValidator(_no_revision_suffix)]
LoopRole = Literal["developer", "tester", "contrarian"]
DEFAULT_SUB_LOOP = "main"  # Tasks that name no sub-loop belong to this one.


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- action items ---------------------------------------------------------

class Trigger(StrEnum):
    REENTER_KEY = "reenter_key"                    # RAM-only key lost; a cloud task is held.
    NODE_OFFLINE = "node_offline_mid_loop"         # A worker vanished while holding a lease.
    SCHEMA_APPROVAL = "schema_needs_approval"      # A Loop Schema waits for the operator.
    RETRIES_EXHAUSTED = "retries_exhausted"        # runs.max_retries is used up.
    REVIEW_BLOCKED = "review_blocked"              # A review ended in BLOCK: accept it or unblock.
    REPO_SETUP = "repo_setup_suggested"            # Suggestion only: the operator approves any repo.


class ActionItem(BaseModel):
    action_id: str
    run_id: str | None = None
    trigger: Trigger
    ref: str = ""        # task_id (offline, retries) or provider_id (reenter_key).
    detail: str = ""     # Short, free of keys and provider bodies.
    status: Literal["open", "resolved"] = "open"
    created_at: float
    resolved_at: float | None = None


# --- scoper / planner output and the loop schema -----------------------------

Note = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class Brief(_Strict):
    """What the agents are told besides the goal. In a repo run `files` is also a hard
    limit on what the developer may change (file_scope.py); elsewhere it is advice."""

    files: list[RelativeFile] = Field(default_factory=list, max_length=40)
    invariants: list[Note] = Field(default_factory=list, max_length=20)
    risks: list[Note] = Field(default_factory=list, max_length=20)


class SubLoop(_Strict):
    sub_loop_id: SubLoopId
    goal: str = Field(min_length=1, max_length=500)
    roles: list[LoopRole] = Field(default_factory=lambda: ["developer", "tester", "contrarian"],
                                  min_length=1, max_length=3)
    depends_on: list[SubLoopId] = Field(default_factory=list, max_length=19)
    max_attempts: int = Field(default=3, ge=1, le=10)
    brief: Brief | None = None
    role_models: RunModels = Field(default_factory=dict)  # Replaces the run's list per role.
    fixes_bug: bool = False  # In a repo: a new test must show the bug before anyone fixes it (bug_proof.py).


class LoopSchema(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    run_id: RunIdStr
    sub_loops: list[SubLoop] = Field(min_length=1, max_length=20)
    requires_approval: bool = True  # Opens a schema_needs_approval action item.

    @model_validator(mode="after")
    def _graph_is_sound(self):
        ids = [s.sub_loop_id for s in self.sub_loops]
        if len(set(ids)) != len(ids):
            raise ValueError("sub_loop_id values must be unique")
        needs = {s.sub_loop_id: set(s.depends_on) for s in self.sub_loops}
        if any(dep not in needs for deps in needs.values() for dep in deps):
            raise ValueError("depends_on names an unknown sub-loop")
        while needs:  # Peel off sub-loops with nothing left to wait for.
            ready = [i for i, deps in needs.items() if not deps]
            if not ready:
                raise ValueError("depends_on contains a cycle")
            needs = {i: deps - set(ready) for i, deps in needs.items() if i not in ready}
        return self


class ScoperOutput(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    topic: str = Field(min_length=1, max_length=200)
    summary: str = Field(max_length=2000)
    assumptions: list[str] = Field(default_factory=list, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)
    loop_schema: LoopSchema


# --- branch conventions ------------------------------------------------------

PROTECTED = {"main", "master", "develop", "trunk", "production"}
PROTECTED_PREFIXES = ("release/", "hotfix/")
_NAMESPACED = re.compile(
    r"^(?:wip/(?P<wr>[A-Za-z0-9]+)/(?P<ws>[a-z0-9][a-z0-9_-]*?)"
    r"|ckpt/(?P<cr>[A-Za-z0-9]+)/(?P<cs>[a-z0-9][a-z0-9_-]*?)-a(?P<attempt>\d+)"
    r"|quarantine/(?P<qr>[A-Za-z0-9]+))(?:-r(?P<rev>\d+))?$")


class BranchRuleError(ValueError):
    """A branch the loop is not allowed to create or move."""


def wip_branch(run_id: str, sub_loop: str) -> str:
    return f"wip/{run_id}/{sub_loop}"


def proof_id(sub_loop: str) -> str:
    """The sub-loop of the task that writes the test for a part that fixes a bug."""
    return sub_loop[:34].rstrip("-_") + "-proof"


def owner(sub_loops: list[dict], name: str | None) -> dict | None:
    """The stored sub-loop a task's sub_loop_id belongs to; its bug's test counts as part of it."""
    return next((s for s in sub_loops if name and (s["sub_loop_id"] == name or s.get("fixes_bug")
                                                   and proof_id(s["sub_loop_id"]) == name)), None)


def is_test(path: str) -> bool:
    p = PurePosixPath(path.lower())
    return (bool({"tests", "test", "__tests__"} & set(p.parts[:-1])) or p.name.startswith("test_")
            or bool(re.search(r"(_test\.(py|go)|\.(test|spec)\.\w+)$", p.name)))


def ckpt_branch(run_id: str, sub_loop: str, attempt: int) -> str:
    return f"ckpt/{run_id}/{sub_loop}-a{attempt}"


def quarantine_branch(run_id: str) -> str:
    return f"quarantine/{run_id}"


def parse_branch(name: str) -> dict | None:
    """kind, run_id, sub_loop, attempt and revision of a loop branch, else None."""
    found = _NAMESPACED.match(name)
    if not found:
        return None
    g = found.groupdict()
    kind = "wip" if g["wr"] else "ckpt" if g["cr"] else "quarantine"
    return {"kind": kind, "run_id": g["wr"] or g["cr"] or g["qr"],
            "sub_loop": g["ws"] or g["cs"],
            "attempt": int(g["attempt"]) if g["attempt"] else None,
            "revision": int(g["rev"]) if g["rev"] else 1}


def is_protected(name: str, base_branch: str | None = None) -> bool:
    return name in PROTECTED or name == base_branch or name.startswith(PROTECTED_PREFIXES)


def fallback_branch(name: str, taken: set[str]) -> str:
    """`name`, or `name-r2`, `name-r3`... when it exists with a different base."""
    candidate, n = name, 1
    while candidate in taken:
        n += 1
        candidate = f"{name}-r{n}"
    return candidate


def assert_writable(name: str, base_branch: str | None = None,
                    existing: set[str] | frozenset[str] = frozenset()) -> dict:
    """The rules a worker follows before it commits: raise BranchRuleError, or return
    the parsed branch. wip/ may be moved by its owner; ckpt/ and quarantine/ are
    written once and then never changed."""
    if is_protected(name, base_branch):
        raise BranchRuleError("protected branch")
    parsed = parse_branch(name)
    if parsed is None:
        raise BranchRuleError("branch must be wip/, ckpt/ or quarantine/ in this loop")
    if parsed["kind"] != "wip" and name in existing:
        raise BranchRuleError(f"{parsed['kind']}/ branches are immutable once created")
    return parsed


# --- progress report ---------------------------------------------------------

class ProgressReport(_Strict):
    """What the worker reports after a stage, a WIP commit or a snapshot."""

    run_id: RunIdStr
    sub_loop_id: SubLoopId
    attempt: int = Field(ge=0, le=1000)
    last_completed_stage: Stage | None = None  # None: nothing finished yet.
    verdict: Verdict | None = None
    artifact_refs: list[str] = Field(default_factory=list, max_length=50)  # artifact_ids
    open_blockers: list[Annotated[str, StringConstraints(max_length=300)]] = Field(
        default_factory=list, max_length=20)
    next_action: str = Field(default="", max_length=300)
    branch: BranchName
    base_sha: CommitSha

    @model_validator(mode="after")
    def _branch_matches_report(self):
        try:
            parsed = assert_writable(self.branch)
        except BranchRuleError as exc:
            raise ValueError(str(exc)) from None
        if parsed["run_id"] != self.run_id:
            raise ValueError("branch belongs to a different run")
        if parsed["kind"] != "quarantine" and parsed["sub_loop"] != self.sub_loop_id:
            raise ValueError("branch belongs to a different sub-loop")
        if parsed["kind"] == "ckpt" and parsed["attempt"] != self.attempt:
            raise ValueError("ckpt/ branch attempt does not match the report")
        return self


class ProgressRequest(_Strict):
    node_id: WorkerNodeId
    lease_id: str
    report: ProgressReport
