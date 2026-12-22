"""The one check every repo path passes before the worker reads or writes it."""

from pathlib import Path

from coordinator.names import is_reserved_name


class UnsafePath(ValueError):
    """A path outside the folder it must stay in, or through a link or into .git."""


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def inside(root: Path, relative: str) -> Path:
    """root/relative, or UnsafePath. relative uses "/" and may not exist yet.

    Links are refused even when they point back inside, so a later change of the link's
    target cannot redirect a write.
    """
    parts = relative.split("/")
    if not relative or len(relative) > 240 or any(ord(c) < 32 or c in '\\:*?"<>|' for c in relative):
        raise UnsafePath(f"not a usable path: {relative[:80]!r}")
    for part in parts:
        # Windows drops trailing dots and spaces, and git~1 is the short name of .git.
        if (part in ("", ".", "..") or part != part.rstrip(". ") or is_reserved_name(part)
                or part.lower() == ".git" or part.lower().startswith("git~")):
            raise UnsafePath(f"not a usable path: {relative[:80]!r}")
    path = root
    for part in parts:
        path = path / part
        if _is_link(path):
            raise UnsafePath(f"path goes through a link: {relative[:80]!r}")
    if not path.resolve().is_relative_to(root.resolve()):
        raise UnsafePath(f"path leaves its folder: {relative[:80]!r}")
    return path


def repo_folders(root: Path | None) -> list[str]:
    """Names of the git repositories directly under root. Links and nested ones don't count."""
    if root is None or not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir()
                  if not p.name.startswith(".") and not _is_link(p) and (p / ".git").is_dir())
