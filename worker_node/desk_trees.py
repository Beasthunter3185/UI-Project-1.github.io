"""The folders of this PC the assistant may read. The owner allows each one here, on the PC.

A folder is known outside by its name only. Hidden files, links and files that usually hold secrets do not exist
for the assistant: not in lists, not in a search, not when asked for by name.
"""

import os
import re
import stat
from pathlib import Path

from .lookups import MAX_BYTES, MAX_HITS
from .paths import UnsafePath, inside
from .planning_looks import SECRET

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}")
MAX_FILES = 20_000
_SKIP = {"node_modules", "__pycache__", "venv", "$recycle.bin", "system volume information", "appdata"}
_PRIVATE = re.compile(r"(^|/)[^/]*(password|passwort|wallet)[^/]*$|\.(ovpn|ppk|gpg|asc|rdp|psafe3|1pux)$", re.I)
_SYSTEM = ("SYSTEMROOT", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "APPDATA", "LOCALAPPDATA")


def check(name: str, path: Path) -> None:
    """ValueError if this folder may not be allowed."""
    if not NAME.fullmatch(name):
        raise ValueError("The name may use letters, digits, - and _, at most 39 of them.")
    if not path.is_absolute() or not path.is_dir():
        raise ValueError(f"{name}: this must be the full path of an existing folder.")
    real, home = path.resolve(), Path.home().resolve()
    if real == Path(real.anchor) or home.is_relative_to(real):
        raise ValueError(f"{name}: a whole drive or your whole user folder is too much. Choose a folder inside it.")
    system = [Path(os.environ[k]).resolve() for k in _SYSTEM if os.environ.get(k)]
    if any(real.is_relative_to(s) for s in system) or any(p.startswith(".") for p in real.parts):
        raise ValueError(f"{name}: hidden folders and those of Windows and its programs cannot be allowed.")


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith((".", "~$")) or entry.is_symlink() or entry.is_junction():
        return True
    flags = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(flags & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


class FolderTree:
    """The same questions as planning_looks.CommitTree answers, for a plain folder."""

    def __init__(self, root: Path):
        self.root, self.files, self.cut = root.resolve(), [], False
        todo = [("", self.root)]
        while todo and not self.cut:
            prefix, folder = todo.pop()
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
            except OSError:
                continue
            for entry in entries:
                path = prefix + entry.name
                try:
                    if _hidden(entry) or SECRET.search(path) or _PRIVATE.search(path):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in _SKIP:
                            todo.append((path + "/", Path(entry.path)))
                    elif entry.is_file(follow_symlinks=False):
                        self.files.append(path)
                except OSError:
                    continue
            self.cut = len(self.files) >= MAX_FILES

    def tracked(self) -> list[str]:
        return self.files

    def text(self, path: str) -> str | None:
        try:
            file = inside(self.root, path)
            if file.stat().st_size > MAX_BYTES:
                return None
            text = file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError, UnsafePath):
            return None
        return None if "\0" in text else text

    def search(self, what: str) -> str:
        hits, needle = [], what.lower()
        for path in self.files:
            for number, line in enumerate((self.text(path) or "").splitlines(), 1):
                if needle in line.lower():
                    hits.append(f"{path}:{number}: {line.strip()[:200]}")
                    if len(hits) == MAX_HITS:
                        return "\n".join(hits) + f"\n[only the first {MAX_HITS} lines found]"
        return "\n".join(hits) or "Nothing found."
