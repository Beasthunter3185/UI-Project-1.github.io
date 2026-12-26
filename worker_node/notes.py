"""Section notes: one small file per part of a repo, listing the files it really changed.

Written from git's own list of changes, never from the model's account of them. A later part
reads the notes of the part it builds on and is shown those files.
"""

import re

from .paths import UnsafePath, inside

FOLDER = "docs/agent-notes"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}")


def path_of(section: str | None) -> str | None:
    return f"{FOLDER}/{section}.md" if section and _NAME.fullmatch(section) else None


def read(root, section: str) -> str:
    path = path_of(section)
    try:
        return inside(root, path).read_text(encoding="utf-8")[:4000] if path else ""
    except (OSError, UnicodeDecodeError, UnsafePath):
        return ""


def listed(text: str) -> list[str]:
    return re.findall(r"^- `(.+?)`", text, re.M)


def write(root, section: str | None, goal: str, changed: list[str]) -> None:
    """Keeps files noted by earlier attempts that are still there."""
    path = path_of(section)
    if not path or not changed:
        return
    try:
        files = sorted({f for f in [*listed(read(root, section)), *changed]
                        if not f.startswith(FOLDER + "/") and inside(root, f).is_file()})
        target = inside(root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        goal = " ".join(goal.split())[:300]
        target.write_text(f"# {section}\n\n{goal}\n\nFiles:\n" + "".join(f"- `{f}`\n" for f in files),
                          encoding="utf-8", newline="\n")
    except (OSError, UnsafePath):
        return  # Notes are a convenience; the change itself must not fail over them.
