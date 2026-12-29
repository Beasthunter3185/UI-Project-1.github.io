"""One isolated git worktree per task attempt, always removed at the end of the attempt.

What survives is the branch: wip/<run>/<sub_loop> keeps every commit, so a retry carries on
from there, and uncommitted files never do. The operator's own checkout is never touched.
"""

import logging
import os
import shutil
import stat
import threading
from pathlib import Path

from coordinator.gate_models import RepoAssignment
from coordinator.loop_schema import assert_writable, ckpt_branch, parse_branch

from .gitops import GitError, commit_of, git
from .paths import UnsafePath, inside, repo_folders

log = logging.getLogger(__name__)
FOLDER = ".agent-worktrees"  # Under WORKER_REPOS_ROOT; the leading dot keeps it off the repo list.


def _force(remove, path, _error) -> None:
    os.chmod(path, stat.S_IWRITE)  # git marks its files read-only.
    remove(path)


class Worktree:
    def __init__(self, repos_root: Path, repo: RepoAssignment):
        if repo.root_path not in repo_folders(repos_root):
            raise UnsafePath(f"no repository named {repo.root_path!r} under WORKER_REPOS_ROOT")
        self.repo = repo
        self.main = inside(repos_root, repo.root_path)
        self.root = repos_root / FOLDER
        self.path = inside(self.root, repo.worktree_path)
        self.marker = self.path.with_name(self.path.name + ".owned")
        self.branch = repo.work_branch
        self.base_sha = ""
        # Cancelling a job does not stop a git call already running in a thread, so cleanup
        # waits for it here.
        self._lock = threading.Lock()
        self._closed = False

    def create(self, start: str | None = None) -> str:
        """Check the work branch out in its own folder. Returns the commit it started from.
        start: used instead of the assignment's base."""
        with self._lock:
            if self._closed:
                raise GitError("the worktree was already closed")
            parsed = assert_writable(self.branch, self.repo.base_ref)
            if parsed["kind"] != "wip":
                raise GitError("work happens on a wip/ branch")
            base = commit_of(self.main, start or self.repo.base_sha or self.repo.base_ref)
            if base is None:
                raise GitError(f"base {self.repo.base_sha or self.repo.base_ref} is not in this repo")
            self._remove()  # Left behind if the worker was killed.
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.marker.write_text(self.branch, encoding="utf-8")
            if commit_of(self.main, f"refs/heads/{self.branch}"):
                git(self.main, "merge-base", "--is-ancestor", base, self.branch)
                git(self.main, "worktree", "add", str(self.path), self.branch)
            else:
                git(self.main, "worktree", "add", "-b", self.branch, str(self.path), base)
            self.base_sha = base
            return base

    def staged(self) -> list[str]:
        """Stage everything and list what differs from the base. A rename lists both paths."""
        with self._lock:
            git(self.path, "add", "--all")
            return [p for p in git(self.path, "diff", "--cached", "--name-only", "--no-renames",
                                   "-z", self.base_sha).split("\0") if p]

    def changed(self, before: str, after: str) -> list[str]:
        """Files that differ between two commits and are there in the later one."""
        with self._lock:
            return [p for p in git(self.path, "diff", "--name-only", "--no-renames", "--diff-filter=d", "-z", before, after).split("\0") if p]

    def commit(self, message: str) -> str | None:
        """Commit everything. None if the branch still equals its base."""
        with self._lock:
            git(self.path, "add", "--all")
            if git(self.path, "status", "--porcelain").strip():
                git(self.path, "commit", "--quiet", "-m", message)
            head = commit_of(self.path, "HEAD")
            return None if head == self.base_sha else head

    def restore(self) -> None:
        """Drop whatever a check wrote, so the next one sees the commit and nothing else."""
        with self._lock:
            git(self.path, "reset", "--hard", "--quiet")
            git(self.path, "clean", "-ffdxq")

    def tracked(self, ref: str = "HEAD") -> list[str]:
        with self._lock:
            return [p for p in git(self.path, "ls-tree", "-r", "-z", "--name-only", ref).split("\0") if p]

    def dirty(self) -> str:
        """Files whose content differs from HEAD. Staged first: plain `git status` also lists
        files that differ only in line endings. restore() undoes the staging."""
        with self._lock:
            git(self.path, "add", "--all")
            return git(self.path, "diff", "--cached", "--name-only", "HEAD").strip()

    def head(self) -> str | None:
        with self._lock:
            return commit_of(self.path, "HEAD")

    def describe(self, sha: str) -> tuple[str, float | None]:
        """The first line of a commit's message and when it was made."""
        with self._lock:
            stamp, _, subject = git(self.path, "log", "-1", "--format=%ct%x00%s", sha).partition("\0")
        return subject.strip()[:300], float(stamp) if stamp.strip().isdigit() else None

    def diff(self, head: str) -> str:
        with self._lock:
            return git(self.path, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                       self.base_sha, head)

    def snapshot(self, attempt: int, head: str) -> str:
        """Write the immutable ckpt/ branch. git refuses if it already exists."""
        with self._lock:
            own = parse_branch(self.branch)
            name = ckpt_branch(own["run_id"], own["sub_loop"], attempt)
            git(self.main, "branch", "--no-track", name, head)
            return name

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._remove()
            except (OSError, GitError) as exc:  # Retried when the task is next set up.
                log.warning("could not remove worktree %s: %s", self.path, exc)

    def _remove(self) -> None:
        if self.path.exists() or self.path.is_symlink() or self.path.is_junction():
            if not self.marker.is_file():
                raise GitError(f"{self.path} exists but was not created by this worker")
            # rmtree removes links themselves and never follows them, unlike some git versions.
            shutil.rmtree(self.path, onexc=_force)
        if self.marker.is_file():
            git(self.main, "worktree", "prune")
            self.marker.unlink()
            if not any(self.marker.parent.iterdir()):
                self.marker.parent.rmdir()  # The run's own, now empty, folder.
