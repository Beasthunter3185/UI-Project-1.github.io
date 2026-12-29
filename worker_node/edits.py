"""Turns a model's answer into files in a worktree, and refuses changes it may not make."""

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .paths import UnsafePath, inside

MAX_FILES, MAX_CHARS = 40, 400_000
_BLOCK = re.compile(r"^=== FILE: (?P<path>[^\r\n]+?) ===[ \t]*\n(?P<body>.*?)^=== END FILE ===[ \t]*$"
                    r"|^=== DELETE: (?P<gone>[^\r\n]+?) ===[ \t]*$", re.M | re.S)
_FENCED = re.compile(r"\A```[\w.+-]*\n(?P<body>.*?)^```[ \t]*\n?\Z", re.M | re.S)
# Files that decide what the checks do. Changing or adding one could make a check meaningless.
_CHECK_FILES = {"conftest.py", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg",
                "ruff.toml", ".ruff.toml", "build-svg.js", ".gitattributes", ".gitmodules",
                "sitecustomize.py", "usercustomize.py"}


# Only with a project's own checks (projects.py), whose commands go through these files.
_PROJECT_FILES = re.compile(r"(package\.json|npm-shrinkwrap\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|\.npmrc|\.mocharc\.\w+|cargo\.toml|makefile|justfile"
                            r"|(jest|vitest|vite|playwright|cypress|eslint|babel)\.config\.\w+|\.eslintrc(\.\w+)?|tsconfig[\w.-]*\.json)")


class EditRejected(ValueError):
    """The answer cannot be applied. The message is shown to the model on its next attempt."""


@dataclass
class Edits:
    write: dict[str, str] = field(default_factory=dict)
    delete: list[str] = field(default_factory=list)


def has_blocks(answer: str) -> bool:
    return _BLOCK.search(answer.replace("\r\n", "\n")) is not None


def parse(answer: str) -> Edits:
    edits, text = Edits(), answer.replace("\r\n", "\n")
    for found in _BLOCK.finditer(text):
        path = (found["path"] or found["gone"]).strip()
        if path in edits.delete or (found["gone"] and path in edits.write):
            raise EditRejected(f"{path} appears twice")
        if found["gone"]:
            edits.delete.append(path)
            continue
        body, fenced = found["body"], _FENCED.match(found["body"])
        if fenced and not path.endswith(".md"):  # Models often wrap a file in a code fence.
            body = fenced["body"]
        # Some models write their whole answer twice. The same content is no question; of two
        # different ones nobody can say which was meant.
        if edits.write.get(path, body) != body:
            raise EditRejected(f"{path} appears twice with different content; give each file once")
        edits.write[path] = body
    if not edits.write and not edits.delete:
        raise EditRejected("the answer has no file blocks in the required format")
    if len(edits.write) + len(edits.delete) > MAX_FILES or sum(map(len, edits.write.values())) > MAX_CHARS:
        raise EditRejected(f"too much at once: at most {MAX_FILES} files and {MAX_CHARS} characters")
    return edits


def is_test(path: str) -> bool:
    p = PurePosixPath(path.lower())
    return (bool({"tests", "test", "__tests__"} & set(p.parts[:-1])) or p.name.startswith("test_")
            or bool(re.search(r"(_test\.py|\.(test|spec)\.\w+)$", p.name)))


def new_tests(found: Edits, base_files: list[str]) -> Edits:
    """Only what tests_first.py may add: new Python files that pytest finds and Python can read."""
    names = {PurePosixPath(p.lower()).name for p in base_files}  # Pytest refuses two of one name in plain folders.
    keep = {}
    for path, text in found.write.items():
        name = PurePosixPath(path.lower()).name
        if not re.fullmatch(r"test_.+\.py|.+_test\.py", name) or name in names:
            continue
        try:
            compile(text, path, "exec", dont_inherit=True)
        except (SyntaxError, ValueError):
            continue
        keep[path] = text
    return Edits(write=keep)


def apply(root: Path, edits: Edits, base_files: list[str], shown: set[str],
          allow_test_edits: bool, project: bool = False) -> None:
    """Write the edits, or raise EditRejected before anything is written.

    base_files: tracked at the base commit. shown: files whose content the model was given;
    overwriting one it never saw would silently drop what was in it.
    """
    base, targets = {p.lower() for p in base_files}, []
    for path in [*edits.write, *edits.delete]:
        try:
            target = inside(root, path)
        except UnsafePath as exc:
            raise EditRejected(str(exc)) from None
        if not allow_test_edits:
            name = PurePosixPath(path.lower()).name
            if name in _CHECK_FILES or project and _PROJECT_FILES.fullmatch(name):
                raise EditRejected(f"{path} controls the automatic checks and may not be changed")
            if path.lower() in base and is_test(path):
                raise EditRejected(f"{path} is an existing test and may not be changed; add a new one")
            # One this run added itself. A model once deleted its own failing test, and the checks passed.
            if path in edits.delete and is_test(path) and not any(is_test(p) for p in edits.write):
                raise EditRejected(f"{path} is a test and may not simply be deleted; if it is wrong, correct it "
                                   "and return the whole file")
        if target.is_dir():
            raise EditRejected(f"{path} is a folder")
        if target.exists() and path not in shown:
            raise EditRejected(f"{path} exists but its content was not shown to you, so it may not "
                               "be replaced. The task must name the file.")
        if path in edits.delete and not target.is_file():
            raise EditRejected(f"{path} does not exist")
        targets.append((path, target))
    for path, target in targets:
        if path in edits.write:
            target.parent.mkdir(parents=True, exist_ok=True)
            inside(root, path)  # Again, now that its folders exist.
            # Keep Windows line endings where the file had them, so the diff shows real changes.
            crlf = target.is_file() and b"\r\n" in target.read_bytes()
            target.write_text(edits.write[path], encoding="utf-8", newline="\r\n" if crlf else "\n")
        else:
            target.unlink()
