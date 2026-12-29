"""Pydantic v2 schemas for nodes, leases, tasks, runs and stage transitions."""

from enum import StrEnum
import json
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, computed_field, model_validator

from .file_scope import StoredFiles
from .node_load import Load
from .tool_ids import StoredTools

LEASE_TTL_SECONDS = 60
HEARTBEAT_SECONDS = 20
# A node is "online" if it registered or sent a heartbeat this recently.
NODE_ONLINE_TTL_SECONDS = LEASE_TTL_SECONDS

def _external_node(node_id: str) -> str:
    if node_id == "coordinator-cloud":  # routing.CLOUD_NODE
        raise ValueError("reserved node_id")
    return node_id


WorkerNodeId = Annotated[str, AfterValidator(_external_node)]
Backend = Literal["ollama", "gemini", "groq", "openrouter", "openai_compat"]


class Stage(StrEnum):
    # Declaration order is the pipeline order.
    FAN_OUT = "FAN_OUT"
    ISOLATE = "ISOLATE"
    RUN = "RUN"
    GOVERN = "GOVERN"
    TRACE = "TRACE"
    REACH = "REACH"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    LEASED = "leased"
    DONE = "done"
    FAILED = "failed"


class Verdict(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    BLOCK = "BLOCK"
    FAIL = "FAIL"


class StageTransition(BaseModel):
    from_stage: Stage
    to_stage: Stage

    @model_validator(mode="after")
    def one_step_forward(self):
        order = list(Stage)
        if order.index(self.to_stage) != order.index(self.from_stage) + 1:
            raise ValueError(f"illegal transition {self.from_stage} -> {self.to_stage}")
        return self


class RunStage(StrEnum):
    # The task pipeline plus BLOCKED, which stops the run's tasks being claimed.
    FAN_OUT = "FAN_OUT"
    ISOLATE = "ISOLATE"
    RUN = "RUN"
    GOVERN = "GOVERN"
    TRACE = "TRACE"
    REACH = "REACH"
    BLOCKED = "BLOCKED"


class Node(BaseModel):
    node_id: str
    hardware: dict[str, Any] = Field(default_factory=dict)
    compute_enabled: bool = False
    last_seen: float
    roles: list[str] = Field(default_factory=list)  # Declared or approved.
    declared_roles: list[str] = Field(default_factory=list)
    approved_roles: list[str] = Field(default_factory=list)
    registered_at: float | None = None
    last_heartbeat_at: float | None = None
    active_model: str | None = None
    backend: str | None = None
    vram_mb: int | None = None
    resume_until: float | None = None  # Until then a restart turns compute on again.


class NodeStatus(Node):
    online: bool
    access: str = "shared"  # own, shared or withdrawn: which token it uses (enroll.py).
    load: Load | None = None  # Latest, only while online.
    seen_at: float = 0  # Last contact, or when it was added or paired: a new PC is not an old one.


class Lease(BaseModel):
    lease_id: str
    task_id: str
    node_id: str
    expires_at: float


class Routing(BaseModel):
    """Where work runs. Safe to show: it never includes a key or URL."""

    provider_id: str | None = None
    kind: str | None = None
    model: str | None = None
    backend: str = "ollama"


class Task(Routing):
    task_id: str
    topic: str
    payload: dict[str, Any] = Field(default_factory=dict)
    stage: Stage = Stage.FAN_OUT
    status: TaskStatus = TaskStatus.QUEUED
    created_at: float
    run_id: str | None = None
    role: str | None = None
    parent_task_id: str | None = None
    failures: int = 0  # Rejected attempts so far.
    attempt: int = 0
    verdict: str | None = None
    claimed_by: str | None = None
    claimed_at: float | None = None
    # Set only on tasks that change files in a repo (repos.py). The path is relative.
    repo_id: str | None = None
    worktree_path: str | None = None
    work_branch: str | None = None
    base_sha: str | None = None
    allowed_files: StoredFiles = None  # None: no limit (file_scope.py).
    bug_step: Literal["test", "fix"] | None = None  # Half of a bug fix (bug_proof.py).
    # tasks.lease_id is deliberately absent: it is part of the holder's upload proof.


class Run(Routing):
    run_id: str
    topic: str
    topic_slug: str
    repo: str | None = None
    branch: str | None = None  # The work branch.
    base_branch: str | None = None
    commit_sha: str | None = None
    stage: RunStage = RunStage.FAN_OUT
    status: str = "open"
    max_retries: int = 2
    spec: dict[str, Any] = Field(default_factory=dict)
    run_dir: str  # Relative to the runs root.
    repo_id: str | None = None
    base_ref: str | None = None
    max_rounds: int | None = None
    stop_hook_policy: dict[str, Any] | None = None
    repo_node_id: str | None = None  # The PC that holds the run's branches.
    fix_of: str | None = None  # The finished run this one corrects (fix_run.py).
    removed_at: float | None = None  # Hidden and stopped (removal.py).
    tools: StoredTools = Field(default_factory=list)  # What was switched on when it was made.
    created_at: float
    updated_at: float

    @classmethod
    def from_row(cls, row) -> "Run":
        policy = row["stop_hook_policy"]
        return cls(**{**dict(row), "spec": json.loads(row["spec"]),
                      "stop_hook_policy": json.loads(policy) if policy else None})

    @computed_field
    def work_branch(self) -> str | None:
        return self.branch

    # Earlier response names, kept for existing clients.
    @computed_field
    def slug(self) -> str:
        return self.topic_slug

    @computed_field
    def path(self) -> str:
        return self.run_dir


class Artifact(BaseModel):
    artifact_id: str
    run_id: str
    task_id: str | None = None
    node_id: str | None = None
    role: str
    kind: str = "output"
    filename: str
    rel_path: str  # Relative to the runs root.
    content_type: str = "application/octet-stream"
    size_bytes: int
    sha256: str
    created_at: float

    @computed_field
    def path(self) -> str:
        return self.rel_path


class RunDetail(Run):
    tasks: list[Task] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
