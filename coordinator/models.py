"""Pydantic v2 schemas for nodes, leases, tasks and stage transitions."""

from enum import StrEnum
import json
from typing import Annotated, Any, Literal

from pydantic import (AfterValidator, AliasChoices, BaseModel, ConfigDict, Field, computed_field,
                      model_validator)

from .names import BranchName, CommitSha, RepoRef, RoleName, Roles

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


class NodeStatus(Node):
    online: bool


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
    attempt: int = 0
    verdict: str | None = None
    claimed_by: str | None = None
    claimed_at: float | None = None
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
    created_at: float
    updated_at: float

    @classmethod
    def from_row(cls, row) -> "Run":
        return cls(**{**dict(row), "spec": json.loads(row["spec"])})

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


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NodeMetadata(Request):
    active_model: str | None = Field(default=None, max_length=200)
    backend: str | None = Field(default=None, max_length=40)
    vram_mb: int | None = Field(default=None, ge=0, le=10_000_000)


class RegisterRequest(NodeMetadata):
    node_id: WorkerNodeId = Field(min_length=1, max_length=64)
    hardware: dict[str, Any] = Field(default_factory=dict)
    roles: Roles | None = None  # None keeps stored roles; [] clears them.


class RolesUpdate(Request):
    roles: Roles


class RoleRoute(Request):
    """Where one chain role runs. Empty means: the run's own routing."""

    provider_id: str | None = None
    preferred_backend: Backend | None = None
    model: str | None = Field(default=None, max_length=200)


class RunCreate(Request):
    topic: str = Field(min_length=1, max_length=200)
    spec: dict[str, Any] = Field(default_factory=dict)
    repo: RepoRef | None = None
    branch: BranchName | None = Field(
        default=None, validation_alias=AliasChoices("branch", "work_branch"))
    base_branch: BranchName | None = None
    commit_sha: CommitSha | None = None
    max_retries: int = Field(default=2, ge=0, le=10)
    provider_id: str | None = None
    preferred_backend: Backend | None = None
    auto_fan_out: bool = True  # Queue one initial developer task with the run.
    # With auto_fan_out: queue tester then contrarian reviews as each task passes.
    # False is single-task mode: the run completes when the developer task does.
    chain_reviews: bool = True
    role_routing: dict[Literal["developer", "tester", "contrarian"], RoleRoute] = Field(
        default_factory=dict)

    @model_validator(mode="after")
    def work_is_not_base(self):
        if "orchestration" in self.spec or "loop_schema" in self.spec:
            raise ValueError("spec.orchestration and spec.loop_schema are reserved")
        if self.branch is not None and self.branch == self.base_branch:
            raise ValueError("work branch must differ from base_branch")
        return self


class UnblockRequest(Request):
    note: str = Field(default="", max_length=500)
    add_retries: int = Field(default=0, ge=0, le=10)


class UploadLeaseRequest(Request):
    node_id: WorkerNodeId
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class UploadLease(BaseModel):
    status: str  # granted, stored or refused
    lease: Lease | None = None


class HeartbeatRequest(NodeMetadata):
    # Only listed leases are renewed, so a lease the worker never received expires.
    lease_ids: list[str] = Field(default_factory=list)


class HeartbeatResponse(BaseModel):
    compute_enabled: bool
    active_lease_ids: list[str]  # A worker must stop any job not listed here.


class ComputeRequest(Request):
    enabled: bool


class TaskCreate(Request):
    topic: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    role: RoleName | None = None
    parent_task_id: str | None = None
    provider_id: str | None = None
    preferred_backend: Backend | None = None

    @model_validator(mode="before")
    @classmethod
    def lift_routing(cls, data):
        """Routing may also be sent inside payload; workers never see it there."""
        if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
            return data
        data, payload = dict(data), dict(data["payload"])
        for key in ("provider_id", "preferred_backend"):
            if key in payload:
                value = payload.pop(key)
                if data.get(key) not in (None, value):
                    raise ValueError(f"conflicting {key}")
                data[key] = value
        return {**data, "payload": payload}


class ClaimRequest(Request):
    node_id: WorkerNodeId


class ReviewInput(BaseModel):
    """Where a review's parent output can be found."""

    parent_node_id: str | None = None  # The node that produced it.
    artifact_id: str | None = None
    sha256: str | None = None


class ClaimResponse(BaseModel):
    task: Task | None = None
    lease: Lease | None = None
    review_input: ReviewInput | None = None


class LeaseProof(Request):
    node_id: WorkerNodeId
    lease_id: str


class AdvanceRequest(LeaseProof):
    to_stage: Stage


class VerdictRequest(LeaseProof):
    verdict: Verdict
    reason: str = Field(default="", max_length=500)
    critique: str = Field(default="", max_length=8000)  # A review's full answer.


class FailRequest(LeaseProof):
    reason: str = Field(default="", max_length=500)
