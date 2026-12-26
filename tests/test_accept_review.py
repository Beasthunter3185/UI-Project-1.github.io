"""Accept anyway: the operator overrules a reviewer's BLOCK (coordinator/overrides.py)."""
import sqlite3
import sys
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, PYTEST, Runner, make_repo, register, repo_run
from repo_helpers import work as repo_work
from test_action_items_v9 import make_v8
from test_chain import by_role, env, start  # noqa: F401  (env is a fixture)
from test_swarm_loop import FakeRunner, work

from coordinator.db import Database
from coordinator.prompting import NO_VERDICT, build_prompt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
GUESS = "PROBLEMS:\n1. `add` might have been meant to subtract.\nVERDICT: BLOCK"
WHY = "The request says add, so adding is right."


def read(client, path):
    return client.get(path, headers=DASH).json()


def accept(client, run_id, review=None, **body):
    review = review or read(client, f"/runs/{run_id}")["blocked_reviews"][0]
    return client.post(f"/runs/{run_id}/accept-review", headers=DASH, json={
        "task_id": review["task_id"], "attempt": review["attempt"], "reason": WHY, **body})


def blocked_by_tester(env, tmp_path, reply=GUESS, **extra):
    app, client, _ = env
    run_id = start(client, **extra)
    work(app, tmp_path, runner=FakeRunner("v1"))
    work(app, tmp_path, runner=FakeRunner(reply))
    assert read(client, f"/runs/{run_id}")["stage"] == "BLOCKED"
    return app, client, run_id


def test_a_block_needs_you_and_says_what_the_reviewer_wrote(env, tmp_path):
    _, client, run_id = blocked_by_tester(env, tmp_path)
    [item] = read(client, "/action-items")
    tester = by_role(client, run_id, "tester")[0]
    assert (item["trigger"], item["ref"]) == ("review_blocked", tester["task_id"])
    assert item["detail"] == "tester: 1. `add` might have been meant to subtract."
    assert read(client, "/notifications")["unread"] == 1
    story = read(client, f"/runs/{run_id}/story")
    assert "meant to subtract" in story["headline"] and "Accept anyway" in story["next_step"]


def test_accepting_goes_on_with_the_next_reviewer_and_is_remembered(env, tmp_path, runs_root):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    reply = accept(client, run_id, reason=f"  {WHY}\n<b>x</b> ")
    assert reply.status_code == 200, reply.text
    assert (reply.json()["stage"], reply.json()["status"]) != ("BLOCKED", "needs_review")
    tester = by_role(client, run_id, "tester")[0]
    assert (tester["status"], tester["verdict"], tester["stage"]) == ("done", "BLOCK", "REACH")
    assert read(client, "/action-items") == []
    work(app, tmp_path, runner=FakeRunner("Fine.\nVERDICT: PASS"))  # The contrarian.
    run = read(client, f"/runs/{run_id}")
    assert (run["stage"], run["status"], len(run["tasks"])) == ("REACH", "completed", 3)
    assert [r["reason"] for r in run["accepted_reviews"]] == [f"{WHY} <b>x</b>"]
    assert run["blocked_reviews"] == []
    story = read(client, f"/runs/{run_id}/story")
    assert "You accepted 1" in story["headline"]
    [step] = [s for s in story["steps"] if "Accepted the work" in s["what"]]
    assert step["who"] == "you" and WHY in step["what"]
    summary = next(runs_root.rglob("summary.md")).read_text()
    assert "## Accepted reviews" in summary and "&lt;b>x" in summary and "<b>" not in summary
    last = [c for c in read(client, f"/runs/{run_id}/checkpoints") if c["task_id"] == tester["task_id"]][-1]
    assert (last["stage"], last["verdict"]) == ("REACH", "BLOCK")


def test_the_last_reviewer_can_be_overruled_too(env, tmp_path):
    app, client, _ = env
    run_id = start(client)
    for reply in ("v1", "Good.\nVERDICT: PASS", GUESS):
        work(app, tmp_path, runner=FakeRunner(reply))
    assert accept(client, run_id).json()["status"] == "completed"


@pytest.mark.parametrize("body,code", [
    ({"reason": "too short"}, 422), ({"reason": "   ab        "}, 422), ({"reason": "x" * 301}, 422),
    ({"attempt": 2}, 409), ({"task_id": "nope"}, 404), ({"extra": 1}, 422)])
def test_bad_requests_change_nothing(env, tmp_path, body, code):
    _, client, run_id = blocked_by_tester(env, tmp_path)
    assert accept(client, run_id, **body).status_code == code
    assert read(client, f"/runs/{run_id}")["accepted_reviews"] == []


def test_only_the_operator_and_only_once(env, tmp_path):
    _, client, run_id = blocked_by_tester(env, tmp_path)
    review = read(client, f"/runs/{run_id}")["blocked_reviews"][0]
    body = {"task_id": review["task_id"], "attempt": 1, "reason": WHY}
    assert client.post(f"/runs/{run_id}/accept-review", json=body, headers=WORKER).status_code == 403
    other = client.post("/runs", json={"topic": "other"}, headers=DASH).json()["run_id"]
    assert accept(client, other, review).status_code == 404
    client.post("/runs/remove", json={"run_ids": [run_id]}, headers=DASH)
    assert accept(client, run_id, review).status_code == 409
    client.post("/runs/restore", json={"run_ids": [run_id]}, headers=DASH)
    assert accept(client, run_id, review).status_code == 200
    assert accept(client, run_id, review).status_code == 409


def test_a_review_without_a_verdict_cannot_be_accepted(env, tmp_path):
    _, client, run_id = blocked_by_tester(env, tmp_path, reply="Hm, hard to say.")
    assert read(client, f"/runs/{run_id}")["blocked_reviews"] == []
    [item] = read(client, "/action-items")  # Still announced: the run did stop.
    assert item["trigger"] == "review_blocked" and NO_VERDICT in item["detail"]
    tester = by_role(client, run_id, "tester")[0]
    assert accept(client, run_id, tester).status_code == 409


def test_work_failed_by_a_reviewer_cannot_be_accepted(env, tmp_path):
    _, client, run_id = blocked_by_tester(env, tmp_path, reply="Wrong.\nVERDICT: FAIL", max_retries=0)
    assert read(client, f"/runs/{run_id}")["blocked_reviews"] == []
    for role in ("tester", "developer"):
        assert accept(client, run_id, by_role(client, run_id, role)[0]).status_code == 409


def test_unblock_still_asks_the_reviewer_again(env, tmp_path):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    old = read(client, f"/runs/{run_id}")["blocked_reviews"][0]
    client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH)
    assert read(client, "/action-items") == []
    assert accept(client, run_id, old).status_code == 409
    work(app, tmp_path, runner=FakeRunner("PROBLEMS:\n1. Something new.\nVERDICT: BLOCK"))
    assert accept(client, run_id, old).status_code == 409  # Not the review that was read.
    [now] = read(client, f"/runs/{run_id}")["blocked_reviews"]
    assert (now["attempt"], now["problem"]) == (2, "1. Something new.")


def test_new_work_is_reviewed_afresh_after_an_accepted_block(env, tmp_path):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    accept(client, run_id)
    work(app, tmp_path, runner=FakeRunner("Broken.\nVERDICT: FAIL"))  # The contrarian.
    work(app, tmp_path, runner=FakeRunner("v2"))
    work(app, tmp_path, runner=FakeRunner(GUESS))
    run = read(client, f"/runs/{run_id}")
    assert run["stage"] == "BLOCKED" and run["blocked_reviews"][0]["attempt"] == 2


def test_another_failed_part_keeps_the_run_blocked(env, tmp_path):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    with app.state.db.transaction() as conn:
        conn.execute("INSERT INTO tasks (task_id, run_id, topic, payload, status, stage, role, created_at) "
                     "VALUES ('other', ?, 't', '{}', 'failed', 'RUN', 'developer', 1)", (run_id,))
    reply = accept(client, run_id)
    assert reply.json()["stage"] == "BLOCKED"
    assert by_role(client, run_id, "tester")[0]["status"] == "done"
    client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH)
    assert by_role(client, run_id, "tester")[0]["status"] == "done"  # The decision stands.


def test_a_repo_run_needs_its_checks_and_keeps_its_gate(app, client, tmp_path):
    make_repo(tmp_path / "repos")
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.patch("/nodes/pc/roles", json={"roles": ["developer", "tester", "contrarian"]}, headers=DASH)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    run_id = repo_run(client, register(client), PYTEST)
    repo_work(app, tmp_path, Runner(GOOD))
    repo_work(app, tmp_path, Runner(GUESS))
    [review] = read(client, f"/runs/{run_id}")["blocked_reviews"]
    # A result that does not cover this attempt: the gate refuses, whatever the operator says.
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE tasks SET attempt = 9 WHERE role = 'developer'")
    assert read(client, f"/runs/{run_id}")["blocked_reviews"] == []
    assert accept(client, run_id, review).status_code == 409
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE tasks SET attempt = 1 WHERE role = 'developer'")
    assert accept(client, run_id, review).status_code == 200


def test_the_record_is_append_only_and_v8_items_survive(env, tmp_path):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    accept(client, run_id)
    for change in ("UPDATE review_overrides SET reason = 'x'", "DELETE FROM review_overrides"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with app.state.db.transaction() as conn:
                conn.execute(change)
    make_v8(tmp_path / "v8.db")
    with Database(tmp_path / "v8.db").transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0] == 3
        conn.execute("UPDATE action_items SET trigger = 'review_blocked' WHERE action_id = 'a1'")


def test_a_run_blocked_before_the_update_can_be_accepted(env, tmp_path):
    app, client, run_id = blocked_by_tester(env, tmp_path)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE events SET data = json_remove(data, '$.problem') WHERE type = 'task.verdict'")
    assert accept(client, run_id).status_code == 200


def test_it_needs_a_passkey():
    from signin import needs_passkey
    assert needs_passkey("POST", "/runs/r1/accept-review", {"task_id": "t", "attempt": 1, "reason": WHY})
    assert not needs_passkey("POST", "/runs/r1/unblock", {})


def test_the_prompt_sends_doubts_to_warn():
    prompt = build_prompt("check it", None, True, "work")
    assert "Never BLOCK or FAIL because the request might have meant something else" in prompt
    assert "missing information" not in prompt
