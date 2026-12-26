"""Short lists: what is left out is counted, and what needs the operator never is."""
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from conftest import DASH, WORKER

from coordinator import actions, db
from coordinator.loop_schema import Trigger

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
DAY = 86400


def get(client, path):
    reply = client.get(path, headers=DASH)
    assert reply.status_code == 200, reply.text
    return reply.json()


def make(client, topic):
    return client.post("/runs", json={"topic": topic}, headers=DASH).json()["run_id"]


def sql(app, query, *args):
    with app.state.db.transaction() as conn:
        return conn.execute(query, args).fetchall()


def finished(client, app, count, days_ago=0.0):
    for index in range(count):
        sql(app, "UPDATE runs SET status = 'completed', stage = 'REACH', updated_at = ? WHERE run_id = ?",
            time.time() - days_ago * DAY - index, make(client, f"done {index}"))


def topics(view):
    return [r["topic"] for r in view["runs"]]


def test_newer_finished_runs_never_push_out_an_unfinished_one(client, app):
    waiting, blocked, busy = (make(client, t) for t in ("waiting", "blocked", "busy"))
    sql(app, "UPDATE runs SET stage = 'BLOCKED', status = 'needs_review' WHERE run_id = ?", blocked)
    sql(app, "UPDATE runs SET status = 'running', stage = 'RUN' WHERE run_id = ?", busy)
    finished(client, app, 30)
    view = get(client, "/runs/overview")
    assert topics(view)[-3:] == ["busy", "blocked", "waiting"] and len(view["runs"]) == 13
    assert view["older"] == 20
    more = get(client, "/runs/overview?more=20")
    assert (len(more["runs"]), more["older"]) == (33, 0)
    client.post("/runs/remove", json={"run_ids": [waiting]}, headers=DASH)
    view = get(client, "/runs/overview")
    assert "waiting" not in topics(view) and view["removed"] == 1
    assert sql(app, "SELECT COUNT(*) FROM runs")[0][0] == 33  # Limits delete nothing.
    assert client.get("/runs/overview", headers=WORKER).status_code == 403


def test_old_finished_runs_are_counted(client, app):
    finished(client, app, 4, days_ago=20)
    view = get(client, "/runs/overview")
    assert (view["runs"], view["older"]) == ([], 4)
    assert topics(get(client, "/runs/overview?more=2")) == ["done 1", "done 0"]
    client.patch("/config", json={"display": {"run_days": 30}}, headers=DASH)
    assert get(client, "/runs/overview")["older"] == 0


def test_stale_means_nobody_started_it_and_nobody_is_asked(client, app):
    for topic in ("forgotten", "plan", "running", "fresh"):
        make(client, topic)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET updated_at = ? WHERE topic != 'fresh'", (time.time() - 4 * DAY,))
        conn.execute("UPDATE runs SET status = 'running' WHERE topic = 'running'")
        plan = conn.execute("SELECT run_id FROM runs WHERE topic = 'plan'").fetchone()[0]
        actions.open_item(conn, Trigger.SCHEMA_APPROVAL, plan, plan)
    found = {r["topic"]: (r["quiet"], r["stale"]) for r in get(client, "/runs/overview")["runs"]}
    assert found == {"forgotten": (True, True), "plan": (True, False), "running": (True, False),
                     "fresh": (False, False)}


def test_every_unread_notification_is_listed(client, app):
    with app.state.db.transaction() as conn:
        for index in range(60):
            actions.open_item(conn, Trigger.REENTER_KEY, None, f"p{index}")
    view = get(client, "/notifications/short")
    assert (view["unread"], len(view["lines"]), view["older"]) == (60, 60, 0)
    client.post("/notifications/read-all", json={}, headers=DASH)
    view = get(client, "/notifications/short")
    assert (view["unread"], len(view["lines"]), view["older"]) == (0, 20, 40)
    assert get(client, "/notifications/short?more=20")["older"] == 20
    sql(app, "UPDATE notifications SET created_at = created_at - ?", 8 * DAY)
    view = get(client, "/notifications/short")
    assert (view["lines"], view["older"]) == ([], 60)


def test_opened_and_closed_are_one_line(client, app):
    with app.state.db.transaction() as conn:
        actions.open_item(conn, Trigger.REENTER_KEY, None, "p", "key lost")
    [first] = get(client, "/notifications/short")["lines"]
    assert first["closed_at"] is None and len(first["unread"]) == 1
    client.post(f"/notifications/{first['unread'][0]}/read", headers=DASH)
    with app.state.db.transaction() as conn:
        actions.resolve_where(conn, Trigger.REENTER_KEY, ref="p")
        actions.open_item(conn, Trigger.REENTER_KEY, None, "p", "again")  # A new item: its own line.
    again, first = get(client, "/notifications/short")["lines"]
    client.post(f"/notifications/{again['unread'][0]}/read", headers=DASH)
    assert [bool(n["unread"]) for n in get(client, "/notifications/short")["lines"]] == [True, False]  # Unread first.
    assert again["closed_at"] is None and first["closed_at"] >= first["opened_at"]
    assert len(first["unread"]) == 1 and first["detail"] == "key lost"  # Closing it is news.


def job(conn, status, task="t1", at=0.0, kind="publish"):
    db._insert(conn, "publish_jobs", {"job_id": uuid.uuid4().hex, "kind": kind, "repo_id": "r", "repo_name": "r",
                                      "github": "o/n", "status": status, "created_at": at, "task_id": task,
                                      "message": f"{task} {status}"})


def test_a_failed_request_leaves_only_after_the_same_work_was_done(client, app):
    with app.state.db.transaction() as conn:
        conn.execute("INSERT INTO repos (repo_id, name, root_path, default_branch, created_at) VALUES ('r', 'r', 'r', 'main', 0)")
        job(conn, "failed", "solved", 1)
        job(conn, "failed", "open", 2)
        job(conn, "failed", None, 3, kind="check")
        job(conn, "done", "solved", 4)
        for index in range(6):
            job(conn, "done", f"d{index}", 10 + index)
    view = get(client, "/publish?short=true")
    shown = [j["message"] for j in view["jobs"]]
    assert shown == [f"d{i} done" for i in (5, 4, 3, 2, 1)] + ["None failed", "open failed"]
    assert view["older"] == 3
    assert get(client, "/publish?short=true&more=20")["older"] == 0
    assert len(get(client, "/publish")["jobs"]) == 10  # An older dashboard sees what it always did.


def test_a_pc_that_was_just_paired_is_not_an_old_one(client, app):
    from test_enroll import pair
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=WORKER)
    sql(app, "UPDATE nodes SET last_seen = 5, registered_at = 5")
    assert get(client, "/nodes")[0]["seen_at"] == 5
    pair(client)
    assert get(client, "/nodes")[0]["seen_at"] > time.time() - 60


def test_only_list_settings_need_no_passkey():
    from signin import needs_passkey
    assert not needs_passkey("PATCH", "/config", {"display": {}, "role_models": {}})
    for body in ({"display": {}, "allowed_checks": ["pytest"]}, {"default_checks": []}, {}):
        assert needs_passkey("PATCH", "/config", body)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_lists_under_node():
    code = r"""
const assert = require("assert"), L = require("./dashboard/lists.js"), D = require("./dashboard/display-settings.js"), S = require("./dashboard/stage.js");
const H = 3600, now = 1e6, node = (node_id, hours, online = false) => ({ node_id, online, seen_at: now - hours * H });
const state = { nodes: [node("new", 1), node("old", 30), node("tied", 30), node("busy", 30), node("on", 99, true), { node_id: "nofield" }],
  runs: [{ status: "running", repo_node_id: "tied" }, { status: "completed", repo_node_id: "old" }],
  run: { tasks: [{ status: "leased", claimed_by: "busy" }, { status: "done", claimed_by: "old" }] } };
const { shown, away } = L.splitNodes(state, 24, now);
assert.deepEqual(away.map((n) => n.node_id), ["old"]); assert.equal(shown.length, 5);
assert.deepEqual(L.choices("x", 0), []);
assert.deepEqual(L.choices("x", 7), [["Show 7 more", 7]]);
assert.deepEqual(L.choices("x", 57), [["Show 20 more of 57", 20]]);
L.set("x", 20); assert.deepEqual(L.choices("x", 37), [["Show 20 more of 37", 40], ["Show fewer", 0]]);
const good = Object.fromEntries(D.FIELDS.map((f) => [f[0], " 9 "]));
assert.equal(D.read(good).run_days, 9);
for (const bad of ["", "0", "1.5", "x", "9999"]) assert.throws(() => D.read({ ...good, run_days: bad }), /whole number from 1 to 365/);
// A forgotten run is not put on show by itself; one the operator picked is.
const runs = [{ run_id: "done", status: "completed" }, { run_id: "forgotten", status: "open", quiet: true }];
assert.equal(S.chooseRun(runs, null), "done"); assert.equal(S.chooseRun(runs, "forgotten"), "forgotten");
assert.equal(S.chooseRun([runs[1]], null), "forgotten");
"""
    done = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_form_has_every_limit_with_the_coordinators_bounds():
    import json

    from coordinator.app_config import Display
    if not shutil.which("node"):
        pytest.skip("node not installed")
    out = subprocess.run(["node", "-p", "JSON.stringify(require('./dashboard/display-settings.js').FIELDS)"],
                         cwd=ROOT, capture_output=True, text=True).stdout
    schema = Display.model_json_schema()["properties"]
    assert {name: (low, high) for name, _, low, high in json.loads(out)} == {
        name: (p["minimum"], p["maximum"]) for name, p in schema.items()}
