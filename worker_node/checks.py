"""The only commands a stop_hook policy can run. Each check name maps to fixed arguments here.

This is an allowlist, not a sandbox: pytest and svg-build run code from the worktree, some of
it just written by a model, under this Windows account. Hence WORKER_ALLOW_CHECKS.
"""

import asyncio
import importlib.util
import os
import re
import secrets
import shutil
import site
import sys
import tempfile
from pathlib import Path

from coordinator.gate_models import OUTPUT_LIMIT, PROJECT, RUNS_CODE, CheckResult, CheckSpec
from coordinator.runtime_keys import redact

from . import proc
from .worktrees import Worktree

SVG_SCRIPT = "docs/orbital/build-svg.js"
MAX_JS_FILES = 300
# What the checks may see of this process's environment. Tokens and keys are not on it.
_ENV = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "LANG", "LC_ALL",
        "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
_GIT_TOKEN = re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_\w+|glpat-[\w-]+")
# pytest is imported before the repo's folder is importable, so a file called pytest.py cannot
# stand in for it. The mark shows pytest really finished: code under test that calls
# os._exit(0) would otherwise look like a pass.
_PYTEST = ("import os, sys, pytest; sys.path.insert(0, os.getcwd()); "
           "code = int(pytest.main(['-q', '-p', 'no:cacheprovider', *sys.argv[2:]])); "
           "print('\\n' + sys.argv[1], code, flush=True); sys.exit(code)")


class CheckUnavailable(Exception):
    """The check cannot run here. That is a failure, never a pass."""


def environment(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV}
    folder = str(home)
    return env | {"HOME": folder, "USERPROFILE": folder, "APPDATA": folder, "LOCALAPPDATA": folder,
                  "TEMP": folder, "TMP": folder, "PYTHONDONTWRITEBYTECODE": "1", "CI": "1",
                  "PYTHONUSERBASE": site.getuserbase()}


def _python_module(name: str) -> None:
    if importlib.util.find_spec(name) is None:
        raise CheckUnavailable(f"{name} is not installed for the worker's Python")


def _node() -> str:
    found = shutil.which("node")
    if not found:
        raise CheckUnavailable("node is not installed")
    return found


def commands(name: str, tracked: list[str], mark: str, only: str | None = None) -> list[list[str]]:
    if name == "pytest":
        _python_module("pytest")
        return [[sys.executable, "-P", "-c", _PYTEST, mark, *([only] if only else [])]]
    if name == "ruff":
        _python_module("ruff")
        return [[sys.executable, "-P", "-m", "ruff", "check", "--no-cache", "."]]
    if name == "node-check":
        files = [f for f in tracked if f.lower().endswith((".js", ".mjs", ".cjs"))]
        if not files:
            raise CheckUnavailable("there are no JavaScript files to check")
        if len(files) > MAX_JS_FILES:
            raise CheckUnavailable(f"more than {MAX_JS_FILES} JavaScript files")
        return [[_node(), "--check", f"./{f}"] for f in files]
    if name == "svg-build":
        if SVG_SCRIPT not in tracked:
            raise CheckUnavailable(f"{SVG_SCRIPT} is missing")
        return [[_node(), SVG_SCRIPT]]
    raise CheckUnavailable("unknown check")  # The policy schema already refuses other names.


def clean(text: str) -> str:
    return _GIT_TOKEN.sub("[redacted]", redact(text)).strip()[-OUTPUT_LIMIT:]


async def run_check(spec: CheckSpec, tree: Worktree, head: str, own: str | None = None, only: str | None = None) -> CheckResult:
    """own: the owner's setting for projects (projects.py). only: one test file to run alone (bug_test.py)."""
    from . import projects, test_output  # Lazy: projects uses this module.
    if spec.name.startswith(PROJECT):
        return await projects.run_check(own, spec.name, tree, head, only)
    seconds, code, output, mark = 0.0, None, "", secrets.token_hex(8)

    def result(status: str) -> CheckResult:
        return CheckResult(name=spec.name, status=status, exit_code=code,
                           duration_seconds=round(seconds, 3), output=clean(output),
                           failing=test_output.failures(output) if status == "failed" and spec.name == "pytest" else None)

    if spec.name in RUNS_CODE and projects.is_apart(own, tree.main.name):
        output = "this repo's code runs only in the separate Linux box on this PC; use its project checks"
        return result("error")
    try:
        todo = commands(spec.name, await asyncio.to_thread(tree.tracked), mark, only)
    except CheckUnavailable as exc:
        output = str(exc)
        return result("error")
    with tempfile.TemporaryDirectory(prefix="agent-check-", ignore_cleanup_errors=True) as home:
        env = environment(Path(home))
        for argv in todo:  # One time limit for the whole check, not per command.
            done = await proc.run(argv, tree.path, env, max(0.1, spec.timeout_seconds - seconds))
            seconds, code = seconds + done.seconds, done.exit_code
            output += done.output
            if code is None:
                output += f"\nstopped after {spec.timeout_seconds} s"
                return result("timeout")
            if code:
                return result("failed")
    if spec.name == "pytest" and f"{mark} 0" not in output:
        output += "\npytest ended early: the code under test stopped the process"
        return result("error")
    if spec.name == "svg-build" and await asyncio.to_thread(tree.dirty):
        output += "\nthe generated file is out of date; rebuild it with " + SVG_SCRIPT
        return result("failed")
    if await asyncio.to_thread(tree.head) != head:
        output += "\nthe check moved the branch"
        return result("error")
    output = output.replace(f"{mark} 0", "")
    return result("passed")
