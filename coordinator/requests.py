"""Request and response bodies of the REST API (Pydantic v2)."""

from typing import Annotated, Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .entities import Backend, Lease, Stage, Task, Verdict, WorkerNodeId
from .file_scope import AllowedFiles
from .gate_models import CheckName, CheckResult, FolderName, FullSha, RepoAssignment, StopHookPolicy
from .names import BranchName, CommitSha, RepoRef, RoleName, Roles
from .node_load import Load
from .role_models import RunModels, TurnRole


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
    # A registered repo (repos.py). The other three need it; a policy is then required.
    repo_id: str | None = None
    base_ref: BranchName | None = None  # Branch or commit; None: the repo's default branch.
    max_rounds: int | None = Field(default=None, ge=1, le=11)  # Attempts; caps max_retries.
    stop_hook_policy: StopHookPolicy | None = None
    provider_id: str | None = None
    preferred_backend: Backend | None = None
    auto_fan_out: bool = True  # Queue one initial developer task with the run.
    # With auto_fan_out: queue tester then contrarian reviews as each task passes.
    # False is single-task mode: the run completes when the developer task does.
    chain_reviews: bool = True
    role_routing: dict[Literal["developer", "tester", "contrarian"], RoleRoute] = Field(
        default_factory=dict)
    # Ordered models per role, tried from the top (hierarchy.py). Also used by the run's
    # sub-loops. A role left out here and in the routing above uses the saved list, if any.
    role_models: RunModels = Field(default_factory=dict)
    take_turns: list[TurnRole] | None = Field(default=None, max_length=2)  # None: the saved setting.

    @model_validator(mode="after")
    def work_is_not_base(self):
        if {"orchestration", "loop_schema", "role_models", "take_turns"} & set(self.spec):
            raise ValueError("spec.orchestration, spec.loop_schema, spec.role_models and spec.take_turns are reserved")
        if set(self.role_models) & set(self.role_routing):
            raise ValueError("a role can be in role_models or role_routing, not both")
        if self.branch is not None and self.branch == self.base_branch:
            raise ValueError("work branch must differ from base_branch")
        if self.repo_id is None and (self.base_ref or self.max_rounds or self.stop_hook_policy):
            raise ValueError("base_ref, max_rounds and stop_hook_policy need a repo_id")
        if self.repo_id is not None and self.stop_hook_policy is None:
            raise ValueError("a repo run needs a stop_hook_policy")
        return self


class UnblockRequest(Request):
    note: str = Field(default="", max_length=500)
    add_retries: int = Field(default=0, ge=0, le=10)


class AcceptReview(Request):
    task_id: str = Field(min_length=1, max_length=64)
    attempt: int = Field(ge=1)  # The one that was read; a newer review is not accepted unseen.
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=300)]


class RunIds(Request):
    run_ids: list[str] = Field(min_length=1, max_length=200)


class UploadLeaseRequest(Request):
    node_id: WorkerNodeId
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class UploadLease(BaseModel):
    status: str  # granted, stored or refused
    lease: Lease | None = None


class HeartbeatRequest(NodeMetadata):
    # Only listed leases are renewed, so a lease the worker never received expires.
    lease_ids: list[str] = Field(default_factory=list)
    load: Load | None = None  # Sent only to a coordinator whose reply said it accepts it.


class HeartbeatResponse(BaseModel):
    accepts: list[str] = Field(default_factory=list)  # Optional fields this version understands.
    compute_enabled: bool
    active_lease_ids: list[str]  # A worker must stop any job not listed here.


class ComputeRequest(Request):
    enabled: bool


class OvernightRequest(Request):
    hours: float = Field(ge=0, le=24)  # 0 ends it.


class TaskCreate(Request):
    topic: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    role: RoleName | None = None
    parent_task_id: str | None = None
    provider_id: str | None = None
    preferred_backend: Backend | None = None
    allowed_files: AllowedFiles | None = None  # Repo tasks only: nothing else may be changed.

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
    # Repo folders this worker has. Older workers send none and never get a repo task.
    repos: list[FolderName] = Field(default_factory=list, max_length=200)
    without_model: bool = False  # Its model cannot run now: only work that needs none. Sent only if `accepts` names it.


class ReviewInput(BaseModel):
    """Where a review's parent output can be found."""

    parent_node_id: str | None = None  # The node that produced it.
    artifact_id: str | None = None
    sha256: str | None = None


class ListingJob(BaseModel):
    """Which file names to read: a folder under the worker's repos root, and a branch or commit."""

    root_path: FolderName
    ref: BranchName
    rules: bool = False  # Also read AGENTS.md. Older workers ignore this.


class LookJob(BaseModel):
    """What a planning model wants to see in a repo (repo_looks.py)."""

    root_path: FolderName
    ref: BranchName
    requests: list[tuple[Literal["READ", "SEARCH", "LIST"], Annotated[str, Field(max_length=200)]]] = Field(max_length=5)


class DeskJob(BaseModel):
    """One step of the assistant on a PC (desk.py): a look into a repo or an allowed folder, by name, or a change in
    a copy of a repo (workspaces.py). Those have a branch."""

    kind: Literal["list", "read", "search", "write", "change", "delete", "rename", "check", "try", "keep", "drop"]
    repo: FolderName | None = None
    ref: BranchName | None = None
    folder: FolderName | None = None
    path: str = Field(default=".", max_length=240)
    from_line: int = Field(default=1, ge=1)
    text: str = Field(default="", max_length=60_000)  # Searched for, or written.
    old: str = Field(default="", max_length=20_000)
    to: str = Field(default="", max_length=240)
    check: CheckName | None = None
    steps: list[Annotated[str, StringConstraints(max_length=400)]] = Field(default_factory=list, max_length=10)  # try: in the page.
    phone: bool = False
    branch: BranchName | None = None
    base: FullSha | None = None  # None: the copy does not exist yet.
    head: FullSha | None = None  # keep: only exactly this.
    title: str = Field(default="", max_length=80)


class FileChange(BaseModel):
    path: str = Field(max_length=400)
    added: int
    removed: int
    added_file: bool = False
    removed_file: bool = False


class DeskState(BaseModel):
    """How the copy stands after a step."""

    base: FullSha | None = None
    head: FullSha | None = None
    files: list[FileChange] = Field(default_factory=list, max_length=200)
    diff: str = Field(default="", max_length=110_000)
    what: str = Field(default="", max_length=500)
    check: CheckResult | None = None
    shot: str = Field(default="", max_length=700_000, repr=False)  # try: the page, a JPEG as base64.
    done: bool = False  # keep and drop: it worked.


class ClaimResponse(BaseModel):
    task: Task | None = None
    lease: Lease | None = None
    review_input: ReviewInput | None = None
    repo: RepoAssignment | None = None  # Set when the task changes files in a repo.
    schematic_reply: bool = False  # The answer goes to /tasks/{id}/reply.
    listing: ListingJob | None = None  # The answer goes to /tasks/{id}/listing.
    look: LookJob | None = None  # The answer goes to /tasks/{id}/look.
    desk: DeskJob | None = None  # The answer goes to /tasks/{id}/desk.


class LeaseProof(Request):
    node_id: WorkerNodeId
    lease_id: str


class LiveReport(LeaseProof):
    pieces: int = Field(ge=0, le=10_000_000)
    seconds: float = Field(ge=0, le=86_400)


class AdvanceRequest(LeaseProof):
    to_stage: Stage


class VerdictRequest(LeaseProof):
    verdict: Verdict
    reason: str = Field(default="", max_length=500)
    critique: str = Field(default="", max_length=8000)  # A review's full answer.


class GateReport(LeaseProof):
    """What the stop_hook checks found on one commit."""

    head_sha: FullSha
    results: list[CheckResult] = Field(min_length=1, max_length=5)
    # Every path that differs from the base commit. Required if the task has a file scope.
    changed_files: list[Annotated[str, Field(max_length=500)]] | None = Field(
        default=None, max_length=1000)
    # Check: every test that failed. Sent only for the fix of a bug (bug_proof.py); a missing check means nobody can tell.
    failing: dict[str, Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=200)]] = Field(default_factory=dict, max_length=5)


class ReplyRequest(LeaseProof):
    """A schematic reply written on the PC (schematic_local.py)."""

    text: str = Field(max_length=200_000)
    model: str = Field(max_length=200)
    truncated: bool = False


class ListingReport(LeaseProof):
    """File names of a repo at one commit (repo_listing.py)."""

    sha: FullSha
    paths: list[Annotated[str, Field(max_length=200)]] = Field(max_length=5000)
    total: int = Field(ge=0)
    rules: str = Field(default="", max_length=6000)  # AGENTS.md, only if the job asked for it.


class LookReport(LeaseProof):
    results: str = Field(max_length=200_000)


class DeskReport(LeaseProof):
    results: str = Field(max_length=40_000)
    state: DeskState | None = None  # Only for a step in a copy.


class FailRequest(LeaseProof):
    reason: str = Field(default="", max_length=500)
