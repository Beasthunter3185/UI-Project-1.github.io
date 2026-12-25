"""The read-only lookup loop of repo tasks (worker_node/lookups.py)."""

import asyncio
import json

import httpx
import pytest
import repo_helpers as repos

from coordinator.usage import Completion
from worker_node import lookups
from worker_node.runner import OllamaRunner, PromptTooLong


@pytest.fixture
def repo(tmp_path):
    path = repos.make_repo(tmp_path / "repos")
    (path / "helpers").mkdir()
    (path / "helpers" / "names.py").write_text("GREETING = 'hello'\n")
    repos.sh(path, "add", "-A")
    repos.sh(path, "commit", "-q", "-m", "helpers")
    (path / ".env").write_text("SECRET=1\n")  # Not tracked.
    return path


def test_a_model_reads_a_file_nobody_named_and_may_then_replace_it(client, app, tmp_path, repo):
    repos.enable(client, roles=("developer", "tester"))
    run_id = repos.repo_run(client, repos.register(client))
    change = repos.GOOD + repos.block("helpers/names.py", "GREETING = 'hi'\n")
    runner = repos.Runner("Let me look.\n=== SEARCH: greeting ===\n=== LIST: helpers ===",
                          "=== READ: ./helpers/names.py ===", change, "ok\nVERDICT: PASS")
    repos.work(app, tmp_path, runner)
    first, second, third = runner.prompts
    assert "=== READ: path/from" in first and "GREETING" not in first
    assert "helpers/names.py:1: GREETING = 'hello'" in second and "3 more time(s)" in second
    assert "[READ ./helpers/names.py]\nGREETING = 'hello'" in third
    task = repos.detail(client, run_id)["tasks"][0]
    assert (task["status"], task["verdict"], task["attempt"], task["failures"]) == ("done", "PASS", 1, 0)
    assert "'hi'" in repos.sh(repo, "show", f"wip/{run_id}/main:helpers/names.py")
    repos.work(app, tmp_path, runner)  # The reviewer is told, and is not offered lookups itself.
    assert "first looked at: search greeting, list helpers, read ./helpers/names.py" in runner.prompts[3]
    assert "=== READ:" not in runner.prompts[3]


def test_only_tracked_files_inside_the_repo_can_be_seen(client, app, tmp_path, repo):
    (tmp_path / "repos" / "outside.txt").write_text("private")
    repos.enable(client)
    repos.repo_run(client, repos.register(client))
    asked = [".env", "../outside.txt", ".git/config", str(repo / ".env")]
    runner = repos.Runner("\n".join(f"=== READ: {p} ===" for p in asked), "=== SEARCH: SECRET ===", repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert runner.prompts[1].count("There is no such file.") == 4
    assert "Nothing found." in runner.prompts[2]
    assert "SECRET=1" not in runner.prompts[2] and "private" not in runner.prompts[2]


def test_the_rounds_are_limited_and_an_endless_asker_fails_the_attempt(client, app, tmp_path, repo):
    repos.enable(client)
    run_id = repos.repo_run(client, repos.register(client))
    runner = repos.Runner(*["=== READ: calc.py ==="] * 9)
    repos.work(app, tmp_path, runner)
    assert len(runner.prompts) == lookups.ROUNDS + 2  # The last one is the reminder of the format.
    assert "cannot look up anything more" in runner.prompts[-1] and "asked this before" in runner.prompts[-1]
    assert repos.detail(client, run_id)["tasks"][0]["failures"] == 1


class Tree:
    def __init__(self, path):
        self.path = path

    def tracked(self):
        return sorted(p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file())


def test_results_that_do_not_fit_are_dropped_and_said_so(tmp_path):
    (tmp_path / "a.txt").write_text("x" * 3000)
    looks, seen = lookups.Lookups(room=10_000), []

    async def ask(extra, asked):
        seen.append(extra)
        if "xxx" in extra:
            raise PromptTooLong("too long")
        return "done" if asked else "=== READ: a.txt ==="

    assert asyncio.run(lookups.converse(looks, Tree(tmp_path), ask, PromptTooLong)) == "done"
    assert "do not fit in your context" in seen[-1] and "cannot look up anything more" in seen[-1]
    assert looks.shown == set()  # So it may not be replaced either.


def test_room_and_large_files(tmp_path):
    assert lookups.Lookups(lookups.room_for(4096, "p" * 8000)).text() == ""  # Not offered at all.
    assert lookups.room_for(16384, "p" * 1000) == 16384 * 9 // 4 - 1000
    (tmp_path / "big.txt").write_text("y" * (lookups.MAX_FILE + 1))
    (tmp_path / "b.txt").write_text("z" * 5000)
    looks = lookups.Lookups(room=lookups.MAX_FILE + 1000)
    looks.look(Tree(tmp_path), [("READ", "big.txt"), ("READ", "b.txt")])
    assert "may not be replaced" in looks.results[0] and "no room left" in looks.results[0]
    assert looks.shown == set()


def test_a_loose_code_block_gets_one_reminder_and_costs_nothing(client, app, tmp_path, repo):
    repos.enable(client)
    run_id = repos.repo_run(client, repos.register(client))
    loose = "Change calc.py:\n```python\nreturn a + b\n```"
    runner = repos.Runner(loose, repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert "could not be used" in runner.prompts[1] and loose in runner.prompts[1]
    task = repos.detail(client, run_id)["tasks"][0]
    assert (task["verdict"], task["attempt"], task["failures"]) == ("PASS", 1, 0)


def said(text="", thinking="", calls=()):
    answer = Completion(text)
    answer.thinking, answer.calls = thinking, tuple(calls)
    return answer


def test_a_reply_without_text_is_understood_or_asked_again(client, app, tmp_path, repo):
    repos.enable(client)
    run_id = repos.repo_run(client, repos.register(client))
    runner = repos.Runner(
        said(calls=[{"name": "repo_browser.open_file", "arguments": {"path": "helpers/names.py", "line_start": 1}}]),
        said(thinking="I should look.\n=== SEARCH: add ==="), said(thinking="Hm."), repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert "GREETING = 'hello'" in runner.prompts[1] and "calc.py:1:" in runner.prompts[2]
    assert "had no text in it" in runner.prompts[3]
    task = repos.detail(client, run_id)["tasks"][0]
    assert (task["verdict"], task["failures"]) == ("PASS", 0)


def test_only_empty_replies_fail_with_the_real_reason(client, app, tmp_path, repo):
    repos.enable(client)
    run_id = repos.repo_run(client, repos.register(client))
    repos.work(app, tmp_path, repos.Runner(said(thinking="Hm."), said(thinking="Hm again.")))
    task = repos.detail(client, run_id)["tasks"][0]
    assert task["payload"]["critique"] == "the model returned no text, only its reasoning"
    kept = next((tmp_path / "output-pc" / "rejected").glob("*.txt")).read_text()
    assert "Hm again." in kept


def test_invented_tool_calls():
    calls = [{"name": "search", "arguments": '{"query": "tax"}'}, {"name": "print_tree", "arguments": {}},
             {"name": "run_shell", "arguments": {"path": "x"}}, {"name": "open", "arguments": "not json"},
             {"name": "write_file", "arguments": {"path": "a.py", "text": "x"}}]
    assert lookups.from_calls(calls) == [("SEARCH", "tax"), ("LIST", ".")]


def test_the_runner_keeps_what_ollama_sends_beside_the_text():
    lines = [{"response": "", "thinking": "Let me "}, {"response": "", "thinking": "see."},
             {"response": "", "tool_calls": [{"function": {"name": "open", "arguments": {"path": "a"}}}]},
             {"response": "", "done": True, "done_reason": "stop"}]
    runner = OllamaRunner("http://test")

    async def go():
        await runner.aclose()
        runner._http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))))
        return await runner.generate("p", "m", lambda: None)

    answer = asyncio.run(go())
    assert answer == "" and answer.thinking == "Let me see." and answer.calls[0]["name"] == "open"


def test_a_second_unusable_answer_fails_and_is_kept_on_the_pc(client, app, tmp_path, repo):
    repos.enable(client)
    run_id = repos.repo_run(client, repos.register(client))
    runner = repos.Runner("first", "still no blocks")
    repos.work(app, tmp_path, runner)
    task = repos.detail(client, run_id)["tasks"][0]
    assert task["failures"] == 1 and "still no blocks" not in str(task)
    kept = list((tmp_path / "output-pc" / "rejected").glob("*.txt"))
    assert [p.read_text() for p in kept] == ["still no blocks"]


@pytest.mark.parametrize("line", [
    "=== READ: x.py ===", "=== READ: x.py", "READ: x.py", "**READ: `x.py`**", "[READ x.py]", "- === read: x.py ===", "=== READ: `x.py` ==="])
def test_near_misses_count_as_requests(line):
    assert lookups.requests(f"I need this first.\n{line}\n") == [("READ", "x.py")]


def test_prose_is_not_a_request():
    for line in ("Read: the file is wrong", "I READ x.py", "List of changes: none", "READ the file first", "reads x.py]"):
        assert lookups.requests(line) == [], line


def test_an_answer_is_never_taken_for_a_request():
    assert lookups.requests(repos.GOOD + "=== READ: x ===") == []
    assert lookups.requests("> `=== read: x.py ===`") == [("READ", "x.py")]


def test_the_same_attempt_goes_on_where_it_was():
    kept = lookups.Kept()
    looks = kept.get("a", None, "")
    assert kept.get("a", None, "") is looks and kept.get("b", None, "") is not looks
