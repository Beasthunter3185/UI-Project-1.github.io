"""Schemas for publishing finished agent branches to GitHub."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from .gate_models import FolderName, FullSha, _Strict
from .names import BranchName

GITHUB = r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}$"
_URL = re.compile(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?")
JobStatus = Literal["queued", "running", "done", "failed"]


def github_name(url: str | None) -> str | None:
    """owner/name of a github.com repo url, or None if it is not exactly that."""
    found = _URL.fullmatch(url or "")
    name = found.group(1) if found else ""
    return name if re.fullmatch(GITHUB, name) and name.split("/")[1] not in (".", "..") else None


class CheckRequest(_Strict):
    repo_id: str


class PublishRequest(_Strict):
    task_id: str
    open_pr: bool = True


class PublisherClaim(_Strict):
    folders: list[FolderName] = Field(max_length=500)  # Repos this publisher can read.


class PublisherJob(BaseModel):
    """Everything the publisher needs. It checks the names and commits again itself."""

    job_id: str
    kind: Literal["check", "publish"]
    github: Annotated[str, StringConstraints(pattern=GITHUB)]
    root_path: FolderName
    default_branch: BranchName
    source_branch: BranchName | None = None  # ckpt/..., in the local repo.
    head_sha: FullSha | None = None
    branch: Annotated[str, StringConstraints(pattern=r"^agent/[a-z0-9]+/[a-z0-9_-]+$")] | None = None
    open_pr: bool = False
    title: str = ""
    body: str = ""


class PublisherReply(BaseModel):
    job: PublisherJob | None = None


class PublisherResult(_Strict):
    ok: bool
    message: str = Field(max_length=500)
    pr_url: Annotated[str, StringConstraints(
        pattern=r"^https://github\.com/[A-Za-z0-9._/-]{1,200}/pull/\d+$")] | None = None


class Job(BaseModel):
    job_id: str
    kind: str
    repo_name: str
    run_id: str | None
    task_id: str | None
    branch: str | None
    open_pr: bool
    status: JobStatus
    message: str | None  # While queued: why nobody took it yet (publish.explain).
    pr_url: str | None
    created_at: float
    finished_at: float | None


class ReadyPart(BaseModel):
    """A finished, checked and reviewed part that the operator may publish."""

    task_id: str
    run_id: str
    topic: str
    part: str
    repo_name: str
    github: str | None  # None: the repo has no github.com url yet.
    default_branch: str
    branch: str
    head_sha: str


class PublishView(BaseModel):
    configured: bool  # PUBLISHER_AUTH_TOKEN is set on the coordinator.
    last_seen: float | None  # None: no publisher has called since the coordinator started.
    online: bool
    folders: list[str] | None = None  # Repo folders the running publisher sees; None: not running.
    ready: list[ReadyPart]
    jobs: list[Job]
    older: int = 0  # Requests left out of jobs (only with short=true).
