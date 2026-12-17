"""Pydantic v2 schemas for nodes, leases, tasks and stage transitions."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

LEASE_TTL_SECONDS = 60
HEARTBEAT_SECONDS = 20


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


class Node(BaseModel):
    node_id: str
    hardware: dict[str, Any] = Field(default_factory=dict)
    compute_enabled: bool = False
    last_seen: float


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


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterRequest(Request):
    node_id: str = Field(min_length=1, max_length=64)
    hardware: dict[str, Any] = Field(default_factory=dict)


class HeartbeatRequest(Request):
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
