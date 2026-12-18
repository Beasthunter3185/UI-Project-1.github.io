"""Worker-side schemas and the exception shared across modules."""

from pydantic import BaseModel, ConfigDict, Field


class LeaseLost(Exception):
    """The job may no longer run: compute is OFF, or the lease is gone or expired."""


class TaskPayload(BaseModel):
    """Expected shape of coordinator.models.Task.payload."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)
    model: str | None = Field(default=None, min_length=1)


class TaskResult(BaseModel):
    task_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")  # Used as a file name.
    topic: str
    model: str
    prompt: str
    response: str
    completed_at: float


class GpuInfo(BaseModel):
    name: str
    vram_mb: int


class HardwareProfile(BaseModel):
    hostname: str
    os: str
    cpu: str
    physical_cores: int | None
    logical_cores: int | None
    ram_gb: float
    gpus: list[GpuInfo] = Field(default_factory=list)
    local_models: list[str] = Field(default_factory=list)
