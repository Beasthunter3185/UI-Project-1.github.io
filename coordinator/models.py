"""Pydantic v2 schemas for nodes, leases, tasks and stage transitions."""

from enum import StrEnum
from typing import Annotated, Any

from pydantic import (AfterValidator, BaseModel, ConfigDict, Field,
                      StringConstraints, computed_field, model_validator)

LEASE_TTL_SECONDS = 60
HEARTBEAT_SECONDS = 20
# A node is "online" if it registered or sent a heartbeat this recently.
NODE_ONLINE_TTL_SECONDS = LEASE_TTL_SECONDS

# Roles and filenames become path components, so both are tightly restricted.
ROLE_PATTERN = r"^[a-z][a-z0-9_-]{0,31}$"
FILENAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
_RESERVED = {"con", "prn", "aux", "nul",
             *(f"{port}{n}" for port in ("com", "lpt") for n in range(10))}


def is_reserved_name(name: str) -> bool:
    """Windows device names stay reserved even with an extension (nul.txt)."""
    return name.split(".")[0].lower() in _RESERVED


def _not_reserved(role: str) -> str:
    if is_reserved_name(role):
        raise ValueError("reserved device name")
    return role


KIND_PATTERN = r"^[a-z][a-z0-9_-]{0,15}$"

RoleName = Annotated[str, StringConstraints(pattern=ROLE_PATTERN),
                     AfterValidator(_not_reserved)]
Roles = Annotated[list[RoleName], Field(max_length=16)]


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


class Task(BaseModel):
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


class Run(BaseModel):
    run_id: str
    topic: str
    topic_slug: str
    repo: str | None = None
    branch: str | None = None
    stage: RunStage = RunStage.FAN_OUT
    status: str = "open"
    max_retries: int = 2
    spec: dict[str, Any] = Field(default_factory=dict)
    run_dir: str  # Relative to the runs root.
    created_at: float
    updated_at: float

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
    node_id: str = Field(min_length=1, max_length=64)
    hardware: dict[str, Any] = Field(default_factory=dict)
    roles: Roles | None = None  # None keeps stored roles; [] clears them.


class RolesUpdate(Request):
    roles: Roles


class RunCreate(Request):
    topic: str = Field(min_length=1, max_length=200)
    spec: dict[str, Any] = Field(default_factory=dict)
    repo: str | None = Field(default=None, max_length=500)
    branch: str | None = Field(default=None, max_length=200)
    max_retries: int = Field(default=2, ge=0, le=10)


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


class ClaimRequest(Request):
    node_id: str


class ClaimResponse(BaseModel):
    task: Task | None = None
    lease: Lease | None = None


class LeaseProof(Request):
    node_id: str
    lease_id: str


class AdvanceRequest(LeaseProof):
    to_stage: Stage


class FailRequest(LeaseProof):
    reason: str = Field(default="", max_length=500)
