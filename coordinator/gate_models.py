"""Schemas for repositories, stop_hook policies and gate reports.

A policy names checks; it never holds a command. The worker owns the command behind each name.
"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .names import BranchName, RepoRef, is_reserved_name
from .tool_ids import StoredTools, ToolId

PROJECT = "project:"  # A project's own check. Its command is known only to the PC that has it (worker_node/projects.py).
FixedCheck = Literal["pytest", "node-check", "ruff", "svg-build"]
CheckName = FixedCheck | Annotated[str, StringConstraints(pattern=r"^project:[a-z0-9][a-z0-9-]{0,23}$")]
SHOWN, FIXED = "bug-shown", "bug-fixed"  # Not in a policy: what the two steps of a bug fix must show (bug_proof.py).
ResultName = CheckName | Literal["bug-shown", "bug-fixed"]
RUNS_CODE = ("pytest", "svg-build")  # Fixed checks that run the repo's code in the PC owner's account.
CheckStatus = Literal["passed", "failed", "timeout", "error"]
OUTPUT_LIMIT = 4000
URL_HOSTS = ("https://github.com/", "https://gitlab.com/", "https://bitbucket.org/")


def _folder(value: str) -> str:
    if value.endswith(".") or is_reserved_name(value):
        raise ValueError("not a usable folder name")
    return value


def _known_host(value: str) -> str:
    if not value.startswith(URL_HOSTS):
        raise ValueError("url must be https on github.com, gitlab.com or bitbucket.org")
    return value


# One path component: no separators, drive letters, leading dots or "..".
FolderName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$"),
                       AfterValidator(_folder)]
RepoUrl = Annotated[RepoRef, AfterValidator(_known_host)]
FullSha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RepoCreate(_Strict):
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
    root_path: FolderName  # Looked up under the worker's own WORKER_REPOS_ROOT.
    url: RepoUrl | None = None
    default_branch: BranchName = "main"
    allow_cloud_review: bool = False


class RepoUpdate(_Strict):
    """Fields left out stay as they are."""

    allow_cloud_review: bool | None = None
    url: RepoUrl | None = None
    tools: list[ToolId] | None = Field(default=None, max_length=20)


class Repo(RepoCreate):
    repo_id: str
    created_at: float
    tools: StoredTools = Field(default_factory=list)  # Switched on for new runs.
    project_checks: list[str] = Field(default_factory=list)  # What some PC offers for it (project_checks.py).
    apart: bool = False  # Its code runs only in a PC's separate Linux box.


class CheckSpec(_Strict):
    name: CheckName
    required: bool = True
    timeout_seconds: int = Field(default=300, ge=5, le=900)


class StopHookPolicy(_Strict):
    checks: list[CheckSpec] = Field(min_length=1, max_length=4)
    allow_test_edits: bool = False  # Existing tests and check settings may be changed.

    @model_validator(mode="after")
    def _usable(self):
        names = [c.name for c in self.checks]
        if len(set(names)) != len(names):
            raise ValueError("each check may appear once")
        if not any(c.required for c in self.checks):
            raise ValueError("at least one check must be required")
        return self


class Merge(BaseModel):
    """A finished part's verified commit, to be merged by the PC (combine.py)."""

    part: str
    sha: FullSha


class BugStep(BaseModel):
    """Which half of a bug fix this is (bug_proof.py)."""

    kind: Literal["test", "fix"]
    start: FullSha | None = None  # fix: where the first step started. What it added since is the test.
    output: str = ""  # fix: what that test said.


class RepoAssignment(BaseModel):
    """What a worker needs to set up a repo task. Sent only in the claim reply."""

    root_path: str
    base_ref: str
    base_sha: str | None = None  # None: the worker resolves base_ref and reports it.
    work_branch: str
    worktree_path: str  # Relative to the worker's worktrees root.
    policy: StopHookPolicy
    allowed_files: list[str] | None = None  # None: no limit (file_scope.py).
    merges: list[Merge] = Field(default_factory=list)  # Merged before the work starts.
    combine: bool = False  # The merge itself is the work: no model unless something is wrong.
    bug: BugStep | None = None
    known: dict[str, list[str]] = Field(default_factory=dict)  # Check: tests that failed before the work.
    repeat: bool = False  # Run a failing check again before it counts.
    tools: list[str] = Field(default_factory=list)  # Ids it may use, if installed there (tools.py).


class CheckResult(_Strict):
    name: ResultName
    status: CheckStatus
    exit_code: int | None = None
    duration_seconds: float = Field(ge=0, le=100_000)
    output: str = Field(default="", max_length=OUTPUT_LIMIT)
    # Every test that failed, by name; None: the output does not say. Stays on the PC: older coordinators refuse new keys.
    failing: list[str] | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _passed_means_zero(self):
        if self.status == "passed" and self.exit_code != 0:
            raise ValueError("a passed check has exit code 0")
        return self


class GateOutcome(BaseModel):
    passed: bool
    attempt: int
