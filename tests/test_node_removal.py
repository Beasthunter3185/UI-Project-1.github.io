"""Removing a PC: what stands in the way, what is left behind, and the way back."""
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, Runner, enable, make_repo, register, repo_run, work
from test_enroll import pair

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))


def away(app, node="pc"):
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE nodes SET last_seen = ? WHERE node_id = ?", (time.time() - 999, node))


def ask(client, node="pc"):
    return client.get(f"/nodes/{node}/removal", headers=DASH).json()


def post(client, verb, node="pc"):
    return client.post(f"/nodes/{node}/{verb}", headers=DASH)


def names(client, path="/nodes"):
    return [n["node_id"] for n in client.get(path, headers=DASH).json()]


@pytest.fixture
def tied(client, app, tmp_path):
    """A run whose work is done on pc and whose review nobody has picked up."""
    make_repo(tmp_path / "repos")
    enable(client)
    run_id = repo_run(client, register(client))
    work(app, tmp_path, Runner(GOOD))
    away(app)
    return run_id


def test_an_unfinished_run_stands_in_the_way(client, app, tied):
    assert '"Fix add in calc.py"' in ask(client)["blocked"]
    assert post(client, "remove").status_code == 409
    assert names(client) == ["pc"]
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET stage = 'BLOCKED', status = 'needs_review'")
    assert post(client, "remove").status_code == 409
    client.post("/runs/remove", json={"run_ids": [tied]}, headers=DASH)
    assert ask(client)["blocked"] == ""
    assert post(client, "remove").status_code == 204
    assert names(client) == []
    client.post("/runs/restore", json={"run_ids": [tied]}, headers=DASH)
    [item] = [i for i in client.get(f"/runs/{tied}/preflight", headers=DASH).json() if i["id"] == "pc"]
    assert (item["level"], item["title"]) == ("fail", "pc was removed")


def test_many_runs_are_counted(client, app):
    enable(client)
    for index in range(5):
        client.post("/runs", json={"topic": f"run {index}"}, headers=DASH)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET repo_node_id = 'pc'")
    away(app)
    assert '"run 4", "run 3", "run 2" and 2 more' in ask(client)["blocked"]


def test_finished_work_is_named_but_does_not_stop_it(client, app, tmp_path):
    make_repo(tmp_path / "repos")
    enable(client)
    repo_run(client, register(client), chain_reviews=False)
    work(app, tmp_path, Runner(GOOD))
    away(app)
    found = ask(client)
    assert found == {"blocked": "", "unpublished": ["Fix add in calc.py (main, demo)"]}
    assert post(client, "remove").status_code == 204


def test_online_or_holding_a_task(client, app):
    enable(client)
    client.post("/runs", json={"topic": "t"}, headers=DASH)
    claim = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    assert claim["lease"] and "online" in ask(client)["blocked"]
    away(app)
    assert "holds a task" in ask(client)["blocked"]
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE leases SET expires_at = 1")
    assert ask(client)["blocked"] == ""  # Its lease has run out, and the task is queued again.
    [item] = client.get("/action-items", headers=DASH).json()
    assert item["trigger"] == "node_offline_mid_loop"
    assert post(client, "remove").status_code == 204
    assert client.get("/action-items", headers=DASH).json() == []


def test_gone_everywhere_and_back_only_through_pairing(client, app):
    hardware = {"tools": [{"id": "context7", "name": "C7", "description": "d", "where": "w",
                           "sends_out": True, "functions": []}]}
    client.post("/nodes/register", json={"node_id": "pc", "hardware": hardware}, headers=WORKER)
    before = client.get("/tools", headers=DASH).json()
    assert before[0]["nodes"] == ["pc"]
    away(app)
    post(client, "remove")
    assert names(client) == [] and client.get("/tools", headers=DASH).json() == []
    assert names(client, "/nodes/removed") == ["pc"]
    assert client.get("/nodes/removed", headers=WORKER).status_code == 403
    assert post(client, "restore").status_code == 204
    assert names(client, "/nodes/removed") == []
    [node] = client.get("/nodes", headers=DASH).json()
    assert (node["access"], node["compute_enabled"]) == ("withdrawn", False)
    assert client.get("/tools", headers=DASH).json() == before
    assert client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER).status_code == 403
    assert post(client, "restore").status_code == 409  # Not removed any more.
    assert post(client, "restore", "nobody").status_code == 404
    own = pair(client, "pc")
    assert client.post("/nodes/register", json={"node_id": "pc"}, headers=own).status_code == 200


def test_asking_to_join_after_removal_is_not_a_takeover(client, app):
    from test_enroll import ask as enroll
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=WORKER)
    enroll(client)
    [waiting] = client.get("/enroll", headers=DASH).json()
    assert (waiting["replaces"], waiting["returns"]) == (True, False)
    away(app, "laptop")
    post(client, "remove", "laptop")
    [waiting] = client.get("/enroll", headers=DASH).json()
    assert (waiting["replaces"], waiting["returns"]) == (False, True)


def test_both_need_a_passkey():
    from signin import needs_passkey
    assert needs_passkey("POST", "/nodes/pc/remove", None) and needs_passkey("POST", "/nodes/pc/restore", None)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_what_the_operator_is_asked():
    code = r"""
const assert = require("assert"), R = require("./dashboard/removed-pcs.js");
assert.equal(R.refusal("pc", { blocked: "it is online" }), "pc cannot be removed yet: it is online.");
assert.equal(R.refusal("pc", { blocked: "" }), ""); assert.equal(R.refusal("pc", null), "");
assert.doesNotMatch(R.question("pc", null), /Finished work/);
const q = R.question("pc", { unpublished: ["a", "b", "c", "d", "e", "f", "g"] });
assert.match(q, /- e\n- and 2 more/); assert.doesNotMatch(q, /- f/);
"""
    done = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
