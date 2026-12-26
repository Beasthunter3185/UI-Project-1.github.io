"""Explained verdicts, unreadable reviews and Ollama's under-reported graphics memory."""

import asyncio

import httpx
import pytest

from coordinator.prompting import NO_VERDICT, build_prompt, judge
from coordinator.usage import Completion
from worker_node.runner import OllamaRunner

from test_chain import by_role, env, get, start  # noqa: F401  (env is a fixture)
from test_swarm_loop import FakeRunner, work


@pytest.mark.parametrize("last,expected", [
    ("VERDICT: FAIL (Due to inaccurate complexity claims).", "FAIL"),
    ("**Verdict: FAIL** (Due to incorrect test assertions)", "FAIL"),
    ("VERDICT: WARN - naming could be clearer", "WARN"),
    ("VERDICT: PASS: meets the request", "PASS"),
])
def test_an_explanation_keeps_the_verdict(last, expected):
    assert judge("Findings.\n" + last, True)[0] == expected


@pytest.mark.parametrize("last", ["VERDICT: PASS or FAIL", "VERDICT: PASS, WARN, FAIL or BLOCK.",
                                  "VERDICT: PASS/FAIL"])
def test_a_choice_is_not_a_verdict(last):
    assert judge(last, True) == ("BLOCK", NO_VERDICT)


def test_the_review_prompt_defines_each_verdict():
    prompt = build_prompt("check it", None, True, "work")
    assert all(f"- {word}:" in prompt for word in ("PASS", "WARN", "FAIL", "BLOCK"))
    assert judge(prompt, True) == ("BLOCK", NO_VERDICT)  # An echo never passes.


def test_memory_counts_at_least_the_loaded_file():
    def reply(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "m:12b", "size_vram": 1024**3}]})
        return httpx.Response(200, json={"models": [{"name": "m:12b", "size": 8 * 1024**3}]})

    async def go():
        runner = OllamaRunner("http://ollama")
        runner._http = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://ollama")
        return await runner.memory("m:12b")

    assert asyncio.run(go()) == (8192, 8192)


class Script:
    """Gives the listed answers in turn and remembers the prompts."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def generate(self, prompt, model, check):
        check()
        self.prompts.append(prompt)
        return self.replies.pop(0)


def chain_to_tester(env, tmp_path):
    app, client, _ = env
    run_id = start(client)
    work(app, tmp_path, runner=FakeRunner("v1"))
    return app, client, run_id


def test_a_missing_verdict_is_asked_for_once(env, tmp_path):  # noqa: F811
    app, client, run_id = chain_to_tester(env, tmp_path)
    runner = Script("It breaks on empty input.", "VERDICT: FAIL")
    work(app, tmp_path, runner=runner)
    assert len(runner.prompts) == 2 and "It breaks on empty input." in runner.prompts[1]
    developer = by_role(client, run_id, "developer")[0]
    assert developer["status"] == "queued"
    assert "It breaks on empty input." in developer["payload"]["critique"]


@pytest.mark.parametrize("replies", [
    ("Looks odd.", "I am not sure."),
    (Completion("The code has a bug in", truncated=True),),
])
def test_an_unusable_review_stops_the_run_without_rework(env, tmp_path, replies):  # noqa: F811
    app, client, run_id = chain_to_tester(env, tmp_path)
    for _ in range(4):  # A cut-off review is retried before the run blocks.
        if get(client, f"/runs/{run_id}")["stage"] == "BLOCKED":
            break
        work(app, tmp_path, runner=Script(*replies))
    developer = by_role(client, run_id, "developer")[0]
    assert get(client, f"/runs/{run_id}")["stage"] == "BLOCKED"
    assert developer["status"] == "done" and "critique" not in developer["payload"]
    assert by_role(client, run_id, "contrarian") == []
