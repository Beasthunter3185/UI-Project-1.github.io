"""Runs git for the worker: fixed settings, no hooks, no network, no prompts."""

import os
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    """git refused or failed."""


# The hooks path does not exist, so a repo's hooks never run here. protocol.allow blocks every
# fetch, push and clone, whatever the repo's own configuration says.
_SETTINGS = {
    "core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.longpaths": "true",
    "core.quotePath": "false", "protocol.allow": "never", "commit.gpgsign": "false",
    "gc.auto": "0", "user.name": "agent-worker", "user.email": "agent-worker@localhost"}
_KEEP = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG")


def git_bytes(cwd: Path, *args: str, stdin: bytes = b"", timeout: float = 120) -> bytes:
    env = {k: v for k, v in os.environ.items() if k.upper() in _KEEP}  # No GIT_* or tokens.
    env |= {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    settings = [part for k, v in _SETTINGS.items() for part in ("-c", f"{k}={v}")]
    try:
        done = subprocess.run(["git", *settings, *args], cwd=cwd, env=env, timeout=timeout,
                              input=stdin, capture_output=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {args[0]}: {type(exc).__name__}") from exc
    if done.returncode:
        detail = done.stderr.decode(errors="replace").strip()[-200:]
        raise GitError(f"git {args[0]} failed: {detail}")
    return done.stdout


def git(cwd: Path, *args: str, timeout: float = 120) -> str:
    return git_bytes(cwd, *args, timeout=timeout).decode("utf-8", errors="replace")


def commit_of(cwd: Path, ref: str) -> str | None:
    try:
        return git(cwd, "rev-parse", "--verify", "--quiet", "--end-of-options",
                   f"{ref}^{{commit}}").strip()
    except GitError:
        return None
