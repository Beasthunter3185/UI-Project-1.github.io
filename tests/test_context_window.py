"""Ollama's context window: always asked for, and the task text never the part that is cut."""
import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError
from repo_helpers import make_repo
from test_worker_repo_tools import assignment

from coordinator.models import Task
from worker_node import context
from worker_node.config import WorkerSettings, load_settings
from worker_node.repo_task import MAX_CONTEXT, RepoTask
from worker_node.runner import OllamaRunner
from worker_node.schemas import TaskPayload

BASE = {"coordinator_url": "http://c:8000", "worker_auth_token": "t", "node_id": "pc"}


def sent_body(num_ctx):
    """The JSON body OllamaRunner posts to /api/generate."""
    seen = []

    def reply(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text=json.dumps({"response": "ok", "done": True}))

    async def go():
        runner = OllamaRunner("http://ollama", num_ctx)
        await runner.aclose()
        runner._http = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://ollama")
        await runner.generate("p", "m", lambda: None)
        await runner.aclose()

    asyncio.run(go())
    return seen[0]


def test_the_window_goes_with_every_request():
    assert sent_body(16384)["options"] == {"num_ctx": 16384}
    assert "options" not in sent_body(None) and "options" not in sent_body(0)


def test_settings_default_and_limits(monkeypatch):
    assert WorkerSettings(**BASE).num_ctx == context.DEFAULT_NUM_CTX == 16384
    assert WorkerSettings(**BASE, num_ctx=0).num_ctx == 0  # Ollama decides.
    assert WorkerSettings(**BASE, num_ctx=32768).num_ctx == 32768
    for bad in (1000, -1, context.MAX_NUM_CTX + 1):
        with pytest.raises(ValidationError):
            WorkerSettings(**BASE, num_ctx=bad)
    monkeypatch.setenv("COORDINATOR_URL", "http://c:8000")
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "t")
    monkeypatch.setenv("NODE_ID", "pc")
    monkeypatch.setenv("OLLAMA_NUM_CTX", "8192")
    assert load_settings().num_ctx == 8192


def test_room_and_overflow():
    assert context.answer_room(16384) == 4096 and context.prompt_room(16384) == 12288
    assert context.answer_room(4096) == 2048  # Never less than 2,048 for the answer.
    assert context.chars_left(None, "x" * 10, 60_000) == 60_000  # Not managed: the old cap.
    assert context.chars_left(16384, "", 60_000) == 12288 * 3
    assert context.chars_left(16384, "", 1_000) == 1_000
    assert context.chars_left(4096, "x" * 10_000, 60_000) == 0
    assert context.overflow(16384, "x" * 36_000) is None
    warning = context.overflow(16384, "x" * 40_000)
    assert "13,334 tokens" in warning and "drop the start" in warning
    assert context.overflow(None, "x" * 10**6) is None


def prompt_for(tmp_path, num_ctx, prompt):
    repo = make_repo(tmp_path / "repos")
    # A big file the task names, and a small one.
    (repo / "big.py").write_text("x = 1\n" * 20_000)  # 120,000 characters.
    (repo / "small.py").write_text("y = 2\n")
    from repo_helpers import sh
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "more")
    task = Task(task_id="t", topic="t", created_at=0, run_id="abcdef123456", attempt=1)
    work = RepoTask(tmp_path / "repos", task, assignment(), TaskPayload(prompt=prompt), num_ctx)
    work.tree.create()
    try:
        return asyncio.run(work.prompt()), work.shown
    finally:
        work.tree.close()


@pytest.mark.parametrize("num_ctx", [4096, 8192, 16384, 32768])
def test_repo_prompts_fit_the_window_with_the_task_first(tmp_path, num_ctx):
    text, shown = prompt_for(tmp_path, num_ctx, "Fix big.py, small.py and calc.py")
    assert text.startswith("Fix big.py") and "=== FILE: path/from" in text
    assert context.overflow(num_ctx, text) is None
    assert "big.py" not in shown  # Too large for any of these windows.
    assert {"small.py", "calc.py"} <= shown  # The small files still fit.


def test_without_a_window_the_old_cap_applies(tmp_path):
    text, shown = prompt_for(tmp_path, None, "Fix small.py and calc.py")
    assert shown == {"small.py", "calc.py"} and len(text) < MAX_CONTEXT
