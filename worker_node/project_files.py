"""The files of one commit, read from git and written to a project's place (projects.py).

Read straight from git's store and not from a checkout: nothing uncommitted comes along, and line endings stay as committed.
"""

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .gitops import git, git_bytes
from .paths import UnsafePath, inside

MOST_BYTES = 400 * 1024 * 1024
# If one of these changes, what is installed may no longer fit.
LISTS = {"package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "pyproject.toml", "requirements.txt",
         "requirements-dev.txt", "uv.lock", "poetry.lock", "setup.py", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum"}


class Unusable(ValueError):
    """This commit cannot be written out."""


@dataclass
class File:
    path: str
    kind: str  # "file", "program" or "link"
    data: bytes


def _entries(repo: Path, head: str) -> list[tuple[str, str, str]]:
    found = []
    for line in git(repo, "ls-tree", "-r", "-z", "--full-tree", head).split("\0"):
        if line:
            about, path = line.split("\t", 1)
            mode, kind, sha = about.split()
            if kind == "blob":  # A submodule is only a pointer to another repo.
                found.append((mode, sha, path))
    return found


def read(repo: Path, head: str) -> list[File]:
    entries, files, at, total = _entries(repo, head), [], 0, 0
    data = git_bytes(repo, "cat-file", "--batch", stdin="".join(f"{sha}\n" for _, sha, _ in entries).encode())
    for mode, _, path in entries:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        total += size
        if total > MOST_BYTES:
            raise Unusable("the repo's files are over 400 MB together")
        if path.startswith("/") or ".." in path.split("/") or ".git" in path.lower().split("/"):
            raise Unusable(f"the repo holds an unusable path: {path[:80]!r}")
        files.append(File(path, {"120000": "link", "100755": "program"}.get(mode, "file"), data[end + 1:end + 1 + size]))
        at = end + 1 + size + 1
    return files


def lists(repo: Path, head: str) -> dict[str, str]:
    return {path: sha for _, sha, path in _entries(repo, head) if path.rsplit("/", 1)[-1] in LISTS}


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        path.unlink()


def empty(folder: Path, keep: list[str]) -> None:
    """Removes everything except folders named in keep, wherever they are. A link is removed itself, never followed.

    Not os.walk: it walks into Windows' junctions, and this would then delete what they point to."""
    for entry in list(os.scandir(folder)):
        path = Path(entry.path)
        if entry.is_symlink() and not (os.name == "nt" and path.is_dir()):
            path.unlink()
        elif entry.is_symlink() or entry.is_junction():
            path.rmdir()  # Only the link.
        elif not entry.is_dir():
            _remove(path)
        elif entry.name not in keep:
            empty(path, keep)
            if not any(path.iterdir()):
                path.rmdir()


def write(folder: Path, keep: list[str], files: list[File]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    empty(folder, keep)
    for file in files:
        try:
            target = inside(folder, file.path)
        except UnsafePath as exc:
            raise Unusable(str(exc)) from None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(file.data)  # A link becomes a small text file, as git does on Windows.
        if file.kind == "program" and os.name != "nt":
            target.chmod(0o755)
