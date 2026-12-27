"""Reads the file names of a repo at one commit (coordinator/repo_listing.py asks for them)."""

import asyncio
from pathlib import Path

from coordinator.models import ListingJob

from . import planning_looks
from .gitops import GitError, commit_of, git
from .jobs import Job
from .paths import UnsafePath, inside, repo_folders

MAX_PATHS, MAX_LENGTH = 5000, 200


def read(repos_root: Path, wanted: ListingJob) -> tuple[str, list[str], int]:
    """(commit, names, how many files there are). Names come from git; no file is opened."""
    if wanted.root_path not in repo_folders(repos_root):
        raise UnsafePath(f"no repository named {wanted.root_path!r} under WORKER_REPOS_ROOT")
    folder = inside(repos_root, wanted.root_path)
    sha = commit_of(folder, wanted.ref)
    if sha is None:
        raise GitError(f"{wanted.ref} is not in this repo")
    names = [n for n in git(folder, "ls-tree", "-r", "-z", "--name-only", "--full-tree",
                            sha).split("\0") if n]
    # Files near the top first, so a cut-off list still shows how the repo is laid out.
    fitting = sorted((n for n in names if len(n) <= MAX_LENGTH), key=lambda n: (n.count("/"), n))
    return sha, fitting[:MAX_PATHS], len(names)


async def run(executor, job: Job, wanted: ListingJob) -> None:
    sha, paths, total = await asyncio.to_thread(read, executor.settings.repos_root, wanted)
    executor.jobs.check(job)
    rules = await asyncio.to_thread(planning_looks.rules, executor.settings.repos_root / wanted.root_path, sha) if wanted.rules else ""
    executor.jobs.check(job)
    await executor.client.listing(job.task_id, job.lease_id, sha, paths, total, rules)
