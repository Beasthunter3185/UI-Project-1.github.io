"""Worker-side schemas and the exception shared across modules."""

from pydantic import BaseModel, ConfigDict, Field


class LeaseLost(Exception):
    """The job may no longer run: compute is OFF, or the lease is gone or expired."""


class TaskPayload(BaseModel):
    """Expected shape of coordinator.models.Task.payload."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    review: bool = False  # The model ends its answer with a VERDICT line.
    rework_on_block: bool = False  # A review's BLOCK also sends the parent back.
    critique: str | None = None  # Set by the coordinator on a reworked task.
    # Review chain (coordinator/chain.py). The worker reads neither: the parent output
    # comes from review_input, and the coordinator holds the task until after_task_id is done.
    reviews: dict[str, str] | None = None
    after_task_id: str | None = None
    # Loop Schema fan-out (coordinator/fanout.py). The coordinator orders tasks by
    # depends_on and picks reviewers from chain_roles; the worker only needs to accept them
    # (sub_loop_id is what its progress reports name).
    sub_loop_id: str | None = None
    goal: str | None = None
    chain_roles: list[str] | None = None
    depends_on: list[str] | None = None


class TaskResult(BaseModel):
    task_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")  # Used as a file name.
    topic: str
    model: str
    prompt: str
    response: str
    completed_at: float
    steps: list[str] = Field(default_factory=list)  # Which local model did what (crew.py).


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
    tools: list[dict] = Field(default_factory=list)  # What is installed (tools.ToolServer.public).
    repo_listing: bool = True  # Tells the coordinator that this version can list file names.
    repo_merge: bool = True  # And that it can merge finished parts (merging.py).
    repo_look: bool = True  # And look into a repo for a planning model (planning_looks.py).
    desk: int = 2  # What it can do for the assistant: 1 looks (desk.py), 2 also changes files in a copy (workspace.py).
    apps: list[str] = Field(default_factory=list)  # Repo folders whose app the assistant may start (apps.py), never the command.
    projects: dict[str, dict] = Field(default_factory=dict)  # Repo folder: names of its own checks, and whether it runs apart (projects.py).
    folders: list[str] = Field(default_factory=list)  # Names of the folders the owner allowed for that, never their paths.
    repos: list[str] = Field(default_factory=list)  # The repos it has.
    context_tokens: int | None = None  # WORKER_CONTEXT_TOKENS: how long a planning prompt may be.
