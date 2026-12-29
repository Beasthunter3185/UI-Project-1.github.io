"""Reads how a project wants to be installed and tested, and suggests commands. The PC's owner reads and changes them before
anything runs. Only files of the newest commit are read, and nothing in them is run here."""

import json
import re
import tomllib
from pathlib import Path

from . import project_files, test_list
from .gitops import GitError, commit_of, git

MOST_LINES = 12
_RUN = re.compile(r"^\s*(?:-\s*)?run:\s*(?!\||>)(\S.{0,200}?)\s*$", re.M)
_ENDLESS = re.compile(r"--watch\b|\bnodemon\b")


def _read(repo: Path, path: str) -> str:
    try:
        return git(repo, "show", f"HEAD:{path}")
    except GitError:
        return ""


def _json(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _node(repo: Path, names: set[str]) -> tuple[list[str], dict[str, str], list[str]]:
    package = _json(_read(repo, "package.json"))
    scripts = {k: v for k, v in (package.get("scripts") or {}).items() if isinstance(v, str)}
    tool, install = next(((t, i) for lock, t, i in (("pnpm-lock.yaml", "pnpm", "pnpm install --frozen-lockfile"), ("yarn.lock", "yarn", "yarn install --frozen-lockfile"),
                                                    ("package-lock.json", "npm", "npm ci"), ("npm-shrinkwrap.json", "npm", "npm ci")) if lock in names),
                         ("npm", "npm install --no-audit --no-fund"))
    checks = {}
    if "lint" in scripts:
        checks["*lint"] = f"{tool} run lint"
    if "test" in scripts and "no test specified" not in scripts["test"] and not _ENDLESS.search(scripts["test"]):
        checks["test"] = f"{tool} test"
    needs = (package.get("engines") or {}).get("node") if isinstance(package.get("engines"), dict) else None
    return [install], checks, [f"It asks for Node {needs}."] if isinstance(needs, str) else []


def _python(repo: Path, names: set[str], apart: bool) -> tuple[list[str], dict[str, str], list[str]]:
    own = ".venv/bin/python" if apart else ".venv/Scripts/python"
    install, extra = [("python3" if apart else "python") + " -m venv .venv"], ""
    try:
        about = tomllib.loads(_read(repo, "pyproject.toml") or "")
    except tomllib.TOMLDecodeError:
        about = {}
    extras = (about.get("project") or {}).get("optional-dependencies") or {}
    extra = next((f"[{e}]" for e in ("test", "tests", "testing", "dev") if e in extras), "")
    if "requirements-dev.txt" in names or "requirements.txt" in names:
        install.append(f"{own} -m pip install -r " + ("requirements-dev.txt" if "requirements-dev.txt" in names else "requirements.txt"))
    if "build-system" in about or "setup.py" in names:
        install.append(f"{own} -m pip install -e .{extra}")
    install.append(f"{own} -m pip install pytest")
    return install, {"test": f"{own} -m pytest -q"}, []


def _one(repo: Path, names: set[str], apart: bool) -> str:
    """How one test file is run alone, if the project's test program is one that is known."""
    if "package.json" in names:
        package = _json(_read(repo, "package.json"))
        said = " ".join(str(v) for v in (package.get("scripts") or {}).values())
        has = {**(package.get("devDependencies") or {}), **(package.get("dependencies") or {})}
        for tool, command in (("vitest", "vitest run {file}"), ("jest", "jest {file}"), ("mocha", "mocha --exit {file}")):
            if tool in has:
                return "npx --no-install " + command
        return "node --test {file}" if "node --test" in said else ""
    if names & {"Cargo.toml", "go.mod"}:
        return ""  # They run packages, not files.
    return (".venv/bin/python" if apart else ".venv/Scripts/python") + " -m pytest -q {file}"


def some_test(repo: Path, head: str) -> str | None:
    """A small test file of the project, to try that command on."""
    found = [(len(f.data), f.path) for f in project_files.read(repo, head)
             if f.kind == "file" and test_list.is_test(f.path) and re.fullmatch(r"[\w./-]+", f.path) and test_list.names(f.path, f.data.decode("utf-8", errors="replace"))]
    return min(found)[1] if found else None


def suggest(repo: Path, apart: bool = True) -> dict:
    """{install, checks, keep, notes, pipeline}. checks: name to command; a * marks one that runs no tests."""
    if commit_of(repo, "HEAD") is None:
        return {"install": [], "checks": {}, "keep": [], "notes": ["The repo has no commit yet."], "pipeline": []}
    files = git(repo, "ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0")
    names = {f for f in files if "/" not in f}
    install, checks, notes, keep = [], {}, [], []
    if "package.json" in names:
        (install, checks, notes), keep = _node(repo, names), ["node_modules"]
    elif names & {"pyproject.toml", "setup.py", "requirements.txt", "requirements-dev.txt"} or any(re.search(r"(^|/)test_\w+\.py$", f) for f in files):
        (install, checks, notes), keep = _python(repo, names, apart), [".venv"]
    elif "Cargo.toml" in names:
        install, checks, keep = ["cargo fetch"], {"test": "cargo test"}, ["target"]
    elif "go.mod" in names:
        install, checks = ["go mod download"], {"test": "go test ./..."}
    else:
        notes.append("Nothing known was found. Write the commands from the project's own instructions.")
    if tests := test_list.count({f.path: f.data.decode("utf-8", errors="replace") for f in project_files.read(repo, "HEAD") if f.kind == "file"})[1]:
        notes.append(f"Tests found in its files: {tests}.")
    pipeline = []
    for path in [f for f in files if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", f)][:6]:
        pipeline += [line for line in _RUN.findall(_read(repo, path)) if line not in pipeline]
    return {"install": install, "checks": checks, "one": _one(repo, names, apart) if checks else "", "keep": keep, "notes": notes, "pipeline": pipeline[:MOST_LINES]}
