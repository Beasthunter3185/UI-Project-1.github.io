"""Looks into a repo at one commit for a planning model (coordinator/repo_looks.py asks).

Reads git's objects, so the operator's checkout and its unsaved changes are never touched. Files
whose names say that they hold secrets are left out: the results leave this PC.
"""

import asyncio
import re
from pathlib import Path

from coordinator import project_rules
from coordinator.models import LookJob

from .gitops import GitError, commit_of, git
from .jobs import Job
from .lookups import MAX_BYTES, MAX_HITS, Lookups
from .paths import UnsafePath, inside, repo_folders

ROOM = 60_000  # Characters of results.
_SECRET = re.compile(r"(^|/)(\.env[^/]*|\.netrc|\.npmrc|\.pypirc|id_(rsa|dsa|ecdsa|ed25519)[^/]*|[^/]*(credential|secret)[^/]*\.[^/]+"
                     r"|[^/]*\.(pem|key|pfx|p12|kdbx|jks))$", re.I)


class CommitTree:
    """The part of a Worktree that lookups need, without checking anything out."""

    path = None

    def __init__(self, folder: Path, sha: str):
        self.folder, self.sha = folder, sha
        # Links are left out: mode 120000 holds a target, not a text.
        listed = [line.split("\t", 1) for line in git(folder, "ls-tree", "-r", "-z", "--full-tree", sha).split("\0") if line]
        self.files = [name for mode, name in listed if mode.startswith("100") and not _SECRET.search(name)]

    def tracked(self) -> list[str]:
        return self.files

    def text(self, path: str) -> str | None:
        try:
            if int(git(self.folder, "cat-file", "-s", f"{self.sha}:{path}")) > MAX_BYTES:
                return None
            text = git(self.folder, "cat-file", "blob", f"{self.sha}:{path}")
        except (GitError, ValueError):
            return None
        return None if "\0" in text else text

    def search(self, what: str) -> str:
        try:  # -F: plain text, never a pattern a model wrote.
            found = git(self.folder, "grep", "-n", "-I", "-i", "-F", "--no-color", "--full-name", "-z", "-e", what, self.sha, "--")
        except GitError:  # Also what git says when nothing matches.
            return "Nothing found."
        known, hits = set(self.files), []
        for line in found.splitlines():
            name, number, text = (line.split("\0", 2) + ["", ""])[:3]
            name = name.removeprefix(self.sha + ":")
            if name in known:
                hits.append(f"{name}:{number}: {text.strip()[:200]}")
        more = f"\n[only the first {MAX_HITS} of {len(hits)} lines]" if len(hits) > MAX_HITS else ""
        return "\n".join(hits[:MAX_HITS]) + more if hits else "Nothing found."


def open_tree(repos_root: Path, root_path: str, ref: str) -> CommitTree:
    if root_path not in repo_folders(repos_root):
        raise UnsafePath(f"no repository named {root_path!r} under WORKER_REPOS_ROOT")
    folder = inside(repos_root, root_path)
    sha = commit_of(folder, ref)
    if sha is None:
        raise GitError(f"{ref} is not in this repo")
    return CommitTree(folder, sha)


def rules(folder: Path, ref: str) -> str:
    """The project's AGENTS.md at that commit, or ""."""
    sha = commit_of(folder, ref)
    try:
        text = git(folder, "cat-file", "blob", f"{sha}:{project_rules.FILE}") if sha else ""
    except GitError:
        return ""
    return project_rules.clip(text)


def look(repos_root: Path, wanted: LookJob) -> str:
    looks = Lookups(ROOM)
    looks.look(open_tree(repos_root, wanted.root_path, wanted.ref), [tuple(one) for one in wanted.requests])
    return looks.results[0].strip()


async def run(executor, job: Job, wanted: LookJob) -> None:
    results = await asyncio.to_thread(look, executor.settings.repos_root, wanted)
    executor.jobs.check(job)  # Nothing leaves this PC without a live lease.
    await executor.client.look(job.task_id, job.lease_id, results)
