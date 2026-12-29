"""A prompt that does not fit the model is refused, and a cut-off answer never reaches a repo."""
import asyncio
import json

import httpx
import pytest
from conftest import DASH
from repo_helpers import GOOD, Runner, block, detail, enable, make_repo, register, repo_run, sh, work
from test_swarm_loop import add_task, worker_settings
from test_swarm_loop import enable as enable_pc
from test_swarm_loop import work as work_plain

from coordinator.usage import Completion
from worker_node import edits
from worker_node.config import WorkerSettings, load_settings
from worker_node.runner import OllamaRunner, PromptTooLong

# Ollama's own words (llm/llama_server.go), and those of some other versions.
TOO_LONG = ("the prompt is longer than the context length currently available to the model; shorten the "
            "prompt, adjust the context length in settings, or use a model with a longer context length")
OTHERS = ("the input length exceeds the context length",
          "request (9000 tokens) exceeds the available context size (4096 tokens), try increasing it")


def ollama(reply, context_tokens=None):
    """The real runner against a pretend Ollama. Returns the answer and what was sent."""
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return reply

    async def go():
        runner = OllamaRunner("http://ollama", context_tokens)
        await runner.aclose()
        runner._http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://ollama")
        return await runner.generate("p", "m", lambda: None)

    return asyncio.run(go()), sent[0]


@pytest.mark.parametrize("tokens, options", [(None, None), (32768, {"num_ctx": 32768})])
def test_ollama_is_told_the_size_and_never_to_drop_text(tokens, options):
    answer, sent = ollama(httpx.Response(200, text='{"response": "hi", "done": true}'), tokens)
    assert answer == "hi" and sent.get("options") == options
    assert sent["truncate"] is False and sent["shift"] is False


@pytest.mark.parametrize("text", [TOO_LONG, *OTHERS])
@pytest.mark.parametrize("status", [400, 500, 200])  # 200: reported inside the stream.
def test_a_prompt_that_does_not_fit_is_named_as_such(status, text):
    with pytest.raises(PromptTooLong, match="WORKER_CONTEXT_TOKENS"):
        ollama(httpx.Response(status, text=json.dumps({"error": text})))


def test_the_task_fails_with_the_reason_and_is_not_sent_again(client, app, tmp_path):
    enable_pc(client)
    task_id, calls = add_task(client), []

    class Full:
        async def generate(self, prompt, model, check):
            calls.append(prompt)
            raise PromptTooLong("the prompt is longer than this PC's model context")

    work_plain(app, tmp_path, runner=Full())
    assert client.get(f"/tasks/{task_id}", headers=DASH).json()["status"] == "failed"
    assert len(calls) == 1  # Unlike an outage: waiting would not make it fit.
    with app.state.db.transaction() as conn:
        events = [str(tuple(row)) for row in conn.execute("SELECT * FROM events")]
    assert any("PromptTooLong: the prompt is longer" in event for event in events)


def test_a_cut_off_answer_changes_nothing_and_the_next_attempt_is_told(client, app, tmp_path):
    repo = make_repo(tmp_path / "repos")
    enable(client)
    run_id = repo_run(client, register(client), chain_reviews=False)
    # Complete enough to pass the checks, but its second file never arrived.
    cut = Completion(GOOD + block("more.py", "x = 1\n").removesuffix("=== END FILE ===\n"), truncated=True)
    runner = Runner(cut, GOOD)
    work(app, tmp_path, runner)
    task = detail(client, run_id)["tasks"][0]
    assert task["status"] == "queued" and "cut off" in task["payload"]["critique"]
    assert sh(repo, "rev-parse", f"wip/{run_id}/main") == sh(repo, "rev-parse", "main")
    work(app, tmp_path, runner)
    assert "cut off" in runner.prompts[1] and detail(client, run_id)["status"] == "completed"


def test_the_setting(tmp_path, monkeypatch):
    for name, value in {"COORDINATOR_URL": "http://test", "WORKER_AUTH_TOKEN": "t", "NODE_ID": "pc",
                        "WORKER_CONTEXT_TOKENS": "16384"}.items():
        monkeypatch.setenv(name, value)
    assert load_settings().context_tokens == 16384 and worker_settings(tmp_path).context_tokens is None
    with pytest.raises(ValueError):
        WorkerSettings(coordinator_url="http://test", worker_auth_token="t", node_id="pc", context_tokens=100)


# --- reasoning that Ollama left in the answer (downloads whose template does not name it) ---
DRAFT = "=== FILE: pages.py ===\n...\n=== END FILE ===\n"
FINAL = "=== FILE: pages.py ===\nstart = (number - 1) * size\n=== END FILE ===\n"


def replied(*chunks):
    return ollama(httpx.Response(200, text="\n".join(map(json.dumps, chunks))))[0]


@pytest.mark.parametrize("text, thought, answer", [
    (f"I will return this:\n{DRAFT}READ secrets.py\n</think>\n\n{FINAL}", f"I will return this:\n{DRAFT}READ secrets.py", FINAL),
    (f"<think>\nhm</think>{FINAL}", "hm", FINAL),
    ("<think>\nnever closed", "never closed", ""),
    ("done\r\n</think>\r\n\r\nVERDICT: PASS", "done", "VERDICT: PASS"),
    (FINAL, "", FINAL),
    ('=== FILE: a.py ===\nTAG = "</think>"\n=== END FILE ===\n', "", '=== FILE: a.py ===\nTAG = "</think>"\n=== END FILE ===\n')])
def test_leaked_reasoning_is_no_part_of_the_answer(text, thought, answer):
    found = replied({"response": text, "done": True})
    assert (found.thinking, str(found)) == (thought, answer)


def test_what_ollama_took_apart_is_left_alone():
    found = replied({"thinking": "hm"}, {"response": "about\n</think>\ntags", "done": True})
    assert (found.thinking, str(found)) == ("hm", "about\n</think>\ntags")


def test_a_draft_in_leaked_reasoning_does_not_spoil_the_change():
    assert edits.parse(replied({"response": f"First:\n{DRAFT}</think>\n{FINAL}", "done": True})).write == {"pages.py": "start = (number - 1) * size\n"}
