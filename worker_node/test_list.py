"""Tells a developer model which checks will run, and which existing tests are about the files at hand, each with its file and line.

Everything is read from the repo, never made up by a model, and nothing is run. The texts stay on this PC: they go into the
prompt of a repo task, which only a model on this PC gets."""

import re
from pathlib import Path

from coordinator.gate_models import PROJECT

from . import projects
from .edits import is_test
from .paths import UnsafePath, inside

MOST_READ, MOST_BYTES = 600, 300_000  # Test files looked at, and the size of one.
MOST_FILES, MOST_NAMES, MOST_CHARS = 8, 8, 2_500
FIXED = {"pytest": "all Python tests of the repo", "ruff": "finds mistakes in Python code without running it",
         "node-check": "reads JavaScript files for syntax errors", "svg-build": "builds the SVG files"}
_NAMES = {
    ".py": re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(test_\w+)", re.M), ".go": re.compile(r"^func[ \t]+(Test\w+)", re.M),
    ".rs": re.compile(r"#\[(?:\w+::)?test\]\s*(?:#\[[^\]]*\]\s*)*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)"),
}
# Also describe: its words often say what the tests in it are about.
_JS = re.compile(r"""^[ \t]*(?:it|test|describe)(?:\.\w+)?\(\s*(?P<q>['"`])(?P<name>.{1,200}?)(?P=q)""", re.M)
_NAMES |= dict.fromkeys((".js", ".mjs", ".cjs", ".ts", ".mts", ".jsx", ".tsx"), _JS)
_COMMON = {"the", "and", "for", "that", "this", "with", "test", "tests", "should", "must", "file", "files", "fix", "add", "when", "from", "not", "are", "is", "src", "lib", "index", "main"}


def names(path: str, text: str) -> list[tuple[int, str]]:
    """[(line, name)] of the tests in one file."""
    pattern = _NAMES.get(Path(path).suffix.lower())
    if pattern is None:
        return []
    group = "name" if pattern is _JS else 1
    return [(text.count("\n", 0, m.start(group)) + 1, " ".join(m[group].split())) for m in pattern.finditer(text)]


def _words(text: str) -> set[str]:
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)  # getBlock and get_block both hold "block".
    return {w.rstrip("s") for w in re.findall(r"[a-z][a-z0-9]{2,}", split.lower().replace("_", " ")) if w not in _COMMON}


def checks(policy, repo: str, setting: str | None) -> str:
    """The checks of this run, in words. A project's own commands come from this PC's owner."""
    own = projects.parse(setting).get(repo)
    lines = []
    for spec in policy.checks:
        name = spec.name.removeprefix(PROJECT)
        found = own.checks.get(name) if own and spec.name.startswith(PROJECT) else None
        lines.append(f"- {name}: " + (f"`{found.command}`, " + ("runs tests" if found.tests else "runs no tests") if found else FIXED.get(name, "the project's own check")))
    return "\n\nThese checks run on your answer:\n" + "\n".join(lines) if lines else ""


def related(root: Path, files: list[str], about: list[str], task: str, room: int) -> str:
    """The existing tests that mention the files the work is about, most fitting first. Empty if none does or there is no room."""
    tests = [f for f in files if is_test(f) and Path(f).suffix.lower() in _NAMES]
    stems = {Path(p).stem.lower() for p in about if not is_test(p)} - {"index", "main", "__init__", "mod", "lib"}
    wanted, found, total = _words(task), [], 0
    for path in tests[:MOST_READ]:
        try:
            place = inside(root, path)
            if place.stat().st_size > MOST_BYTES:
                continue
            text = place.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, UnsafePath):
            continue
        listed = names(path, text)
        total += len(listed)
        mentions = sum(bool(re.search(rf"(?<![\w-]){re.escape(s)}(?![\w-])", f"{path}\n{text}", re.I)) for s in stems)
        fits = {name: len(_words(name) & wanted) for _, name in listed}
        score = 5 * mentions + max(fits.values(), default=0) + 2 * len(_words(Path(path).stem) & wanted)
        if score and (listed or mentions):  # Some projects keep one test per file, without a name in it.
            found.append((-score, path, sorted(listed, key=lambda n: -fits[n[1]])[:MOST_NAMES], len(listed)))
    out, shown = "", 0
    for _, path, best, count in sorted(found)[:MOST_FILES]:
        part = f"\n{path}" + (f" ({count} tests, {len(best)} shown)" if count > len(best) else "") + "".join(f"\n  line {line}: {name[:120]}" for line, name in sorted(best))
        if len(out) + len(part) > min(room, MOST_CHARS) - 200:
            break
        out, shown = out + part, shown + 1
    if not out:
        return ""
    return f"\n\nExisting tests that seem to be about this ({shown} of {len(tests)} test files; {total} tests in all). They must keep passing:{out}"


def count(repo_files: dict[str, str]) -> tuple[int, int]:
    """(test files, tests) in {path: text}."""
    found = [len(names(p, t)) for p, t in repo_files.items() if is_test(p)]
    return sum(1 for n in found if n), sum(found)
