"""File contents in a repo prompt are sized to WORKER_CONTEXT_TOKENS, so the task still fits."""
import asyncio

import pytest
from repo_helpers import make_repo
from test_worker_repo_tools import assignment

from coordinator.models import Task
from worker_node import context
from worker_node.repo_task import MAX_CONTEXT, RepoTask
from worker_node.schemas import TaskPayload


def test_room():
    assert context.answer_room(16384) == 4096 and context.prompt_room(16384) == 12288
    assert context.answer_room(4096) == 2048  # Never less than 2,048 for the answer.
    assert context.chars_left(None, "x" * 10, 60_000) == 60_000  # Not managed: the old cap.
    assert context.chars_left(16384, "", 60_000) == 12288 * 3
    assert context.chars_left(16384, "", 1_000) == 1_000
    assert context.chars_left(4096, "x" * 10_000, 60_000) == 0


def prompt_for(tmp_path, context_tokens, prompt):
    repo = make_repo(tmp_path / "repos")
    # A big file the task names, and a small one.
    (repo / "big.py").write_text("x = 1\n" * 20_000)  # 120,000 characters.
    (repo / "small.py").write_text("y = 2\n")
    from repo_helpers import sh
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "more")
    task = Task(task_id="t", topic="t", created_at=0, run_id="abcdef123456", attempt=1)
    work = RepoTask(tmp_path / "repos", task, assignment(), TaskPayload(prompt=prompt), context_tokens)
    work.tree.create()
    try:
        return asyncio.run(work.prompt()), work.shown
    finally:
        work.tree.close()


@pytest.mark.parametrize("context_tokens", [4096, 8192, 16384, 32768])
def test_repo_prompts_fit_the_window_with_the_task_first(tmp_path, context_tokens):
    text, shown = prompt_for(tmp_path, context_tokens, "Fix big.py, small.py and calc.py")
    assert text.startswith("Fix big.py") and "=== FILE: path/from" in text
    assert context.estimate_tokens(text) <= context.prompt_room(context_tokens)
    assert "big.py" not in shown  # Too large for any of these windows.
    assert {"small.py", "calc.py"} <= shown  # The small files still fit.


def test_without_a_window_the_old_cap_applies(tmp_path):
    text, shown = prompt_for(tmp_path, None, "Fix small.py and calc.py")
    assert shown == {"small.py", "calc.py"} and len(text) < MAX_CONTEXT
