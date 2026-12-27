"""The publisher's own bare copy of a repo, and the only git commands that see the GitHub token.

The agents' repo is only read. Its config, hooks and remotes are never used for GitHub calls,
because code written by a model may have changed them.
"""

import base64
import os
import subprocess
from pathlib import Path

MAX_COMMITS = 200  # A run's parts, their attempts and the merges between them.
AGENT_EMAIL = "agent-worker@localhost"  # worker_node/gitops.py commits under this address.
_BASE = "refs/github/base"
_SETTINGS = {
    "core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.quotePath": "false",
    "credential.helper": "", "protocol.allow": "never", "protocol.https.allow": "always",
    "protocol.file.allow": "always", "http.followRedirects": "false", "gc.auto": "0",
    "push.followTags": "false", "http.lowSpeedLimit": "1000", "http.lowSpeedTime": "60"}
_KEEP = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG")


class PublishError(RuntimeError):
    """A plain reason, shown to the operator."""


def _git(cwd: Path, *args: str, token: str | None = None, timeout: float = 300) -> str:
    env = {k: v for k, v in os.environ.items() if k.upper() in _KEEP}
    env |= {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull}
    if token:  # Through the environment: command lines are visible to other programs.
        login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {login}",
                "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader"}
    settings = [part for k, v in _SETTINGS.items() for part in ("-c", f"{k}={v}")]
    try:
        done = subprocess.run(["git", *settings, *args], cwd=cwd, env=env, timeout=timeout,
                              stdin=subprocess.DEVNULL, capture_output=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PublishError(f"git {args[0]}: {type(exc).__name__}") from exc
    if done.returncode:
        detail = " ".join(done.stderr.decode(errors="replace").split())[-250:]
        if token and ("could not read Username" in detail or "Authentication failed" in detail):
            raise PublishError("GitHub does not accept the token for this repo")
        if token and "error: 403" in detail:
            raise PublishError("the token may not push to this repo (it needs Contents: Read and write)")
        raise PublishError(f"git {args[0]} failed: {detail}")
    return done.stdout.decode("utf-8", errors="replace")


class BareCopy:
    def __init__(self, path: Path, remote: str, token: str, default_branch: str):
        self.path, self.remote, self.token = path, remote, token
        if not (path / "HEAD").is_file():
            path.mkdir(parents=True, exist_ok=True)
            _git(path, "init", "--bare", "--quiet")
        # Fresh each time, so "already on GitHub" below is never judged on an old copy.
        _git(path, "fetch", "--quiet", "--no-tags", "--end-of-options", remote,
             f"+refs/heads/{default_branch}:{_BASE}", token=token)
        self.default_branch = default_branch

    def test_push(self) -> None:
        """Signs in for writing, but sends nothing."""
        _git(self.path, "push", "--dry-run", "--quiet", "--end-of-options", self.remote,
             f"{_BASE}:refs/heads/agent/connection-test", token=self.token)

    def bring(self, repo: Path, branch: str, head: str) -> None:
        """Copy one branch from the agents' repo and make sure it is the checked commit."""
        _git(self.path, "fetch", "--quiet", "--no-tags", "--end-of-options", str(repo),
             f"+refs/heads/{branch}:refs/work/head")
        if _git(self.path, "rev-parse", "refs/work/head").strip() != head:
            raise PublishError("the local branch is not the commit whose checks passed")

    def inspect(self, head: str) -> int:
        """Refuse anything but agent commits on top of what GitHub already has.

        Pushing a commit also publishes everything before it. Without this check, your own
        unpublished work under an agent's branch would go online with it.
        """
        new = f"{_BASE}..{head}"
        emails = _git(self.path, "log", "--format=%ce", new, "--").split()
        if not emails:
            raise PublishError(f"nothing to publish: {self.default_branch} on GitHub already has this work")
        if set(emails) != {AGENT_EMAIL}:
            raise PublishError(f"the work is based on commits that are not in {self.default_branch} on "
                               "GitHub. Push those yourself first, then try again")
        if len(emails) > MAX_COMMITS:
            raise PublishError(f"more than {MAX_COMMITS} commits")
        # Every commit, not only the end result. -m: also what a merge changed.
        files = _git(self.path, "log", "-m", "--no-renames", "--name-only", "--format=", "-z", new, "--")
        blocked = sorted({f for f in files.replace("\n", "\0").split("\0")
                          if f.lower().split("/")[0] == ".github"})
        if blocked:
            raise PublishError(f"changes {blocked[0]}; GitHub settings and workflows are never published")
        return len(emails)

    def push(self, head: str, branch: str) -> None:
        if not branch.startswith("agent/"):
            raise PublishError("only agent/ branches are pushed")
        # No "+" and no --force: GitHub refuses if the branch holds other work.
        _git(self.path, "push", "--quiet", "--end-of-options", self.remote,
             f"{head}:refs/heads/{branch}", token=self.token)
