"""Real git repositories in temp folders, and the real worker run against the real app."""
import asyncio
import subprocess
import time

import httpx
from conftest import DASH, WORKER

from worker_node.client import CoordinatorClient
from worker_node.config import WorkerSettings
from worker_node.executor import Executor
from worker_node.jobs import Jobs

PYTEST = {"checks": [{"name": "pytest", "timeout_seconds": 60}]}


def sh(cwd, *args):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def make_repo(repos_root, name="demo"):
    path = repos_root / name
    (path / "tests").mkdir(parents=True)
    (path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (path / "tests" / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    sh(path, "init", "-q", "-b", "main")
    sh(path, "add", "-A")
    sh(path, "commit", "-q", "-m", "first")
    return path


def block(path, body):
    return f"=== FILE: {path} ===\n{body}=== END FILE ===\n"


GOOD = block("calc.py", "def add(a, b):\n    return a + b\n")
BAD = block("calc.py", "def add(a, b):\n    return a * b\n")


def enable(client, node="pc", roles=("developer",)):
    client.post("/nodes/register", json={"node_id": node, "roles": list(roles)}, headers=WORKER)
    client.post(f"/nodes/{node}/compute", json={"enabled": True}, headers=DASH)
    client.patch(f"/nodes/{node}/roles", json={"roles": list(roles)}, headers=DASH)


def register(client, name="demo", **extra):
    reply = client.post("/repos", json={"name": name, "root_path": name, **extra}, headers=DASH)
    assert reply.status_code == 201, reply.text
    return reply.json()["repo_id"]


def repo_run(client, repo_id, policy=PYTEST, **extra):
    body = {"topic": "Fix add in calc.py", "repo_id": repo_id, "stop_hook_policy": policy, **extra}
    reply = client.post("/runs", json=body, headers=DASH)
    assert reply.status_code == 201, reply.text
    return reply.json()["run_id"]


def detail(client, run_id):
    return client.get(f"/runs/{run_id}", headers=DASH).json()


def gates(client, run_id):
    return client.get(f"/runs/{run_id}/gates", headers=DASH).json()


class Runner:
    """Answers in order and keeps the prompts it was given."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def generate(self, prompt, model, check):
        check()
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        return await reply() if callable(reply) else reply


def work(app, tmp_path, runner, node="pc", during=None, allow=True, **settings):
    """Claim one task and run it. during(jobs, job): runs alongside, e.g. to cancel it."""
    async def go():
        client = CoordinatorClient("http://test", "test-worker", node)
        await client.aclose()
        client._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test", headers=WORKER, timeout=60)
        chosen = WorkerSettings(
            coordinator_url="http://test", worker_auth_token="test-worker", node_id=node,
            output_dir=tmp_path / f"output-{node}", upload_retry_seconds=0,
            repos_root=tmp_path / "repos", allow_checks=allow, **settings)
        jobs = Jobs(600)
        jobs.compute_enabled = True
        executor = Executor(client, jobs, runner, chosen)
        claim = await client.claim(executor.repo_names())
        if claim.task is not None:
            job = jobs.add(claim.lease.lease_id, claim.task.task_id, time.monotonic())
            job.runner_task = asyncio.create_task(
                executor.run(job, claim.task, claim.review_input, claim.repo, claim.schematic_reply,
                             claim.listing, claim.look, claim.desk))
            if during:
                await during(jobs, job)
            await asyncio.wait([job.runner_task])
        await client.aclose()
        return claim

    return asyncio.run(go())


def worktree_leftovers(tmp_path):
    root = tmp_path / "repos" / ".agent-worktrees"
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []
