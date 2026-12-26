"""The run story: real runs through the real worker, told in plain words."""
import pytest
from conftest import DASH, WORKER
from repo_helpers import BAD, GOOD, Runner, make_repo, register, repo_run
from repo_helpers import enable as enable_roles
from repo_helpers import work as repo_work
from test_swarm_loop import FakeRunner, work

from coordinator.usage import Completion, from_ollama

ROLES = ("developer", "tester", "contrarian")


def story(client, run_id):
    reply = client.get(f"/runs/{run_id}/story", headers=DASH)
    assert reply.status_code == 200, reply.text
    return reply.json()


def whats(found):
    return [s["what"] for s in found["steps"]]


def new_run(client, **extra):
    reply = client.post("/runs", json={"topic": "Write a palindrome check", **extra}, headers=DASH)
    assert reply.status_code == 201, reply.text
    return reply.json()["run_id"]


def test_a_finished_chain_reads_in_order(client, app, tmp_path):
    enable_roles(client, roles=ROLES)
    run_id = new_run(client)
    timed = Completion("def is_pal(s): ...", from_ollama(
        {"prompt_eval_count": 50, "eval_count": 40, "eval_duration": 2_000_000_000}))
    work(app, tmp_path, runner=FakeRunner(timed))
    work(app, tmp_path, "Looks right.\nVERDICT: PASS")
    work(app, tmp_path, "No objections.\nVERDICT: PASS")
    found = story(client, run_id)
    assert found["headline"] == "Finished: all 3 step(s) are done." and found["next_step"] == ""
    said = whats(found)
    assert said[0] == "Started the run: Write a palindrome check"
    order = ["Picked up the developer step (attempt 1)", "Finished the developer step",
             "Picked up the tester step (attempt 1)", "Finished the contrarian step", "The run is finished"]
    assert [said.index(line) for line in order] == sorted(said.index(line) for line in order)
    assert {s["who"] for s in found["steps"] if "Picked up" in s["what"]} == {"pc"}
    usage = found["usage"][0]
    assert (usage["role"], usage["output_tokens"], usage["tokens_per_sec"]) == ("developer", 40, 20.0)


def test_a_blocked_run_says_where_it_stopped_and_what_to_do(client, app, tmp_path):
    enable_roles(client, roles=ROLES)
    run_id = new_run(client, chain_reviews=False, max_retries=0)
    work(app, tmp_path, "")  # An empty answer fails, and there are no retries left.
    found = story(client, run_id)
    assert found["stage"] == "BLOCKED"
    assert found["headline"].startswith("Stopped at the developer step (attempt 1 on pc): ")
    assert "empty response" in found["headline"] and "Unblock" in found["next_step"]
    assert found["stopped_at"]["tone"] == "fail"
    assert "Needs you: a task used up its retries" in whats(found)

    client.post(f"/runs/{run_id}/unblock", json={"note": "try a bigger model"}, headers=DASH)
    found = story(client, run_id)
    assert "Unblocked the run: try a bigger model" in whats(found)
    assert found["headline"].startswith("Waiting") and found["stopped_at"] is None


def test_failed_checks_and_retries_in_a_repo_run(client, app, tmp_path):
    make_repo(tmp_path / "repos")
    enable_roles(client)
    run_id = repo_run(client, register(client), chain_reviews=False)
    repo_work(app, tmp_path, Runner(BAD))
    repo_work(app, tmp_path, Runner(GOOD))
    said = whats(story(client, run_id))
    assert "Automatic checks failed: pytest failed" in said
    assert "Automatic checks passed: pytest passed" in said
    assert "The developer step went back in the queue: the attempt failed and it will be tried again" in said
    assert "Picked up the developer step (attempt 2)" in said


def test_offline_pcs_are_explained(client, app):
    enable_roles(client, roles=ROLES)
    run_id = new_run(client)
    client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    said = whats(story(client, run_id))
    assert "The developer step went back in the queue: compute was turned OFF" in said


def test_access_and_unknown_runs(client):
    run_id = new_run(client)
    assert client.get(f"/runs/{run_id}/story", headers=WORKER).status_code == 403
    assert client.get("/runs/nope/story", headers=DASH).status_code == 404


def test_the_story_is_in_summary_md_as_inert_text(client, app, tmp_path, runs_root):
    enable_roles(client, roles=ROLES)
    run_id = new_run(client, chain_reviews=False, max_retries=0)

    class Odd(FakeRunner):
        async def generate(self, prompt, model, check):
            raise RuntimeError("bad | <script> [x](y)")

    work(app, tmp_path, runner=Odd())
    run = client.get(f"/runs/{run_id}", headers=DASH).json()
    text = (runs_root / run["run_dir"] / "summary.md").read_text(encoding="utf-8")
    assert "## Run story" in text and "Stopped at the developer step (attempt 1 on pc)" in text
    assert "<script>" not in text and "bad \\| &lt;script>" in text


@pytest.mark.parametrize("reason, words", [("lease_expired", "stopped answering"),
                                           ("node_registered", "restarted"), ("weird", "weird")])
def test_requeue_reasons(reason, words):
    from coordinator.run_story import _Teller

    teller = _Teller.__new__(_Teller)
    teller.tasks, teller.labels, teller.attempts = {"t": {"role": "tester"}}, {}, {}
    step = teller.tell(0, "task.requeued", {"task_id": "t", "node_id": "pc", "reason": reason})
    assert words in step.what and step.role == "tester"


def test_the_terminal_command_prints_the_story(client, monkeypatch, capsys):
    from coordinator import run_story_cli
    run_id = client.post("/runs", json={"topic": "Write a note"}, headers=DASH).json()["run_id"]
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", DASH["Authorization"].removeprefix("Bearer "))
    monkeypatch.setattr(run_story_cli.httpx, "get",
                        lambda url, headers, **_: client.get(url.split(":8000")[1], headers=headers))
    assert run_story_cli.main([run_id]) == 0
    assert "Started the run: Write a note" in capsys.readouterr().out
