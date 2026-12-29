"""Adding a PC with a code, tokens that speak for one PC only, and load in the heartbeat."""
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from fastapi.testclient import TestClient

from coordinator import enroll
from coordinator.config import Settings, load_settings
from coordinator.main import create_app


def ask(client, node="laptop", token=None):
    token = token or secrets.token_urlsafe(32)
    reply = client.post("/enroll", json={"node_id": node, "token_hash": enroll.hash_token(token),
                                         "hardware": {"hostname": "x", "gpus": []}})
    return token, reply


def pair(client, node="laptop", roles=("developer",)):
    token, reply = ask(client, node)
    assert reply.status_code == 201, reply.text
    done = client.post(f"/enroll/{reply.json()['request_id']}/approve", json={"roles": list(roles)}, headers=DASH)
    assert done.status_code == 204, done.text
    return {"Authorization": f"Bearer {token}"}


def node(client, name="laptop"):
    return next(n for n in client.get("/nodes", headers=DASH).json() if n["node_id"] == name)


def test_from_question_to_first_claim(client, app):
    token, reply = ask(client)
    rid, own = reply.json()["request_id"], {"Authorization": f"Bearer {token}"}
    assert client.get(f"/enroll/{rid}/status").json()["status"] == "pending"
    assert client.post("/nodes/register", json={"node_id": "laptop"}, headers=own).status_code == 401  # Not yet.
    waiting = client.get("/enroll", headers=DASH).json()[0]
    assert waiting["code"] == enroll.pairing_code(rid, enroll.hash_token(token)) and not waiting["replaces"]
    assert client.post(f"/enroll/{rid}/approve", json={"roles": ["developer"]}, headers=DASH).status_code == 204
    assert client.get(f"/enroll/{rid}/status").json()["status"] == "approved"
    seen = node(client)
    assert not seen["online"] and not seen["compute_enabled"]
    assert seen["access"] == "own" and seen["approved_roles"] == ["developer"]
    assert client.post("/nodes/register", json={"node_id": "laptop"}, headers=own).status_code == 200
    client.post("/nodes/laptop/compute", json={"enabled": True}, headers=DASH)
    client.post("/tasks", json={"topic": "t", "payload": {"prompt": "p"}}, headers=DASH)
    claim = client.post("/tasks/claim", json={"node_id": "laptop"}, headers=own).json()
    proof = {"node_id": "laptop", "lease_id": claim["lease"]["lease_id"]}
    path = f"/tasks/{claim['task']['task_id']}"
    assert client.get(path, headers=own).status_code == 200
    assert client.post(path + "/advance", json={**proof, "to_stage": "ISOLATE"}, headers=own).status_code == 200
    with app.state.db.transaction() as conn:
        dump = "".join(str(tuple(r)) for t in ("enrollments", "node_tokens", "events") for r in conn.execute(f"SELECT * FROM {t}"))
    assert token not in dump
    assert client.post(f"/enroll/{rid}/approve", json={"roles": []}, headers=DASH).status_code == 409  # Once only.


def test_a_token_speaks_for_its_own_pc_only(client):
    own = pair(client)
    client.post("/nodes/register", json={"node_id": "other"}, headers=WORKER)
    for path, body in (("/nodes/register", {"node_id": "other"}), ("/nodes/other/heartbeat", {}),
                       ("/tasks/claim", {"node_id": "other"}), ("/tasks/claim", {}), ("/tasks/claim", ["other"]),
                       ("/tasks/t/verdict", {"node_id": "other", "lease_id": "l", "verdict": "PASS"})):
        # Naming itself in a header does not help where the body counts.
        assert client.post(path, json=body, headers=own | {"X-Node-Id": "laptop"}).status_code == 403, path
    upload = "/runs/r/artifacts?role=developer&filename=a.txt"
    assert client.post(upload, content=b"x", headers=own | {"X-Node-Id": "other"}).status_code == 403
    assert client.post(upload, content=b'{"node_id": "laptop"}', headers=own).status_code == 403
    assert client.get("/runs/r/artifacts/a/download", headers=own | {"X-Node-Id": "other"}).status_code == 403
    for path in ("/nodes", "/runs", "/enroll", "/publish"):
        assert client.get(path, headers=own).status_code in (401, 403), path
    assert client.post("/enroll/x/approve", json={"roles": []}, headers=own).status_code in (401, 403)


def test_the_shared_token_no_longer_speaks_for_a_paired_pc(client):
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=WORKER)
    assert node(client)["access"] == "shared"
    own = pair(client)
    assert client.post("/nodes/laptop/heartbeat", json={}, headers=WORKER).status_code == 403
    assert client.post("/nodes/laptop/heartbeat", json={}, headers=own).status_code == 200
    assert client.post("/nodes/register", json={"node_id": "third"}, headers=WORKER).status_code == 200


def test_withdrawing_shuts_a_pc_out_and_requeues_its_work(client):
    own = pair(client)
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=own)
    client.post("/nodes/laptop/compute", json={"enabled": True}, headers=DASH)
    client.post("/tasks", json={"topic": "t", "payload": {"prompt": "p"}}, headers=DASH)
    task = client.post("/tasks/claim", json={"node_id": "laptop"}, headers=own).json()["task"]["task_id"]
    assert client.post("/nodes/laptop/withdraw", headers=DASH).status_code == 204
    assert client.post("/nodes/laptop/heartbeat", json={}, headers=own).status_code == 401
    assert client.get(f"/tasks/{task}", headers=DASH).json()["status"] == "queued"
    assert node(client)["access"] == "withdrawn"
    client.post("/nodes/register", json={"node_id": "old"}, headers=WORKER)
    client.post("/nodes/old/withdraw", headers=DASH)  # A PC on the shared token, too.
    assert client.post("/nodes/register", json={"node_id": "old"}, headers=WORKER).status_code == 403
    assert client.post("/nodes/nobody/withdraw", headers=DASH).status_code == 404
    again = pair(client)  # Back in with a new token.
    assert client.post("/nodes/register", json={"node_id": "laptop"}, headers=again).status_code == 200
    assert client.post("/nodes/register", json={"node_id": "laptop"}, headers=own).status_code == 401


def test_open_requests_are_limited(client, app):
    for i in range(enroll.MAX_OPEN):
        assert ask(client, f"pc{i}")[1].status_code == 201
    assert ask(client, "one-more")[1].status_code == 409
    assert ask(client, "pc0")[1].status_code == 201  # Asking again replaces its own request.
    first = client.get("/enroll", headers=DASH).json()[0]["request_id"]
    assert client.post(f"/enroll/{first}/reject", headers=DASH).status_code == 204
    assert client.get(f"/enroll/{first}/status").json()["status"] == "rejected"
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE enrollments SET created_at = created_at - ?", (enroll.EXPIRE_SECONDS + 1,))
    assert client.get("/enroll", headers=DASH).json() == []


@pytest.mark.parametrize("body", [
    {"node_id": "coordinator-cloud"}, {"node_id": "../x"}, {"node_id": ""}, {"token_hash": "x"},
    {"hardware": {"a": "x" * 9000}}, {"roles": ["developer"]}])
def test_bad_questions(client, body):
    good = {"node_id": "pc", "token_hash": "a" * 64, "hardware": {}}
    assert client.post("/enroll", json=good | body).status_code == 422


def test_codes_depend_on_both_sides():
    codes = {enroll.pairing_code(r, t * 64) for r in ("1", "2") for t in "ab"}
    assert len(codes) == 4 and all(len(c) == 9 and c[4] == "-" for c in codes)


def test_load_is_kept_and_announced(client):
    own = pair(client)
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=own)
    beat = client.post("/nodes/laptop/heartbeat", json={}, headers=own).json()
    assert beat["accepts"] == ["load", "without_model"] and node(client)["load"] is None
    load = {"gpu_total_mb": 12000, "gpu_other_mb": 9000, "on_battery": True, "waiting": "on battery", "later": 1}
    assert client.post("/nodes/laptop/heartbeat", json={"load": load}, headers=own).status_code == 200
    assert node(client)["load"]["gpu_other_mb"] == 9000 and node(client)["load"]["waiting"] == "on battery"
    client.post("/nodes/laptop/heartbeat", json={}, headers=own)
    assert node(client)["load"]["on_battery"] is True  # An older worker does not erase it.


def test_the_shared_token_can_be_turned_off(monkeypatch, tmp_path, runs_root):
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "off"), monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "test-dashboard")
    monkeypatch.delenv("PUBLISHER_AUTH_TOKEN", raising=False)
    with TestClient(create_app(load_settings(), db_path=tmp_path / "o.db", runs_root=runs_root)) as c:
        for value in ("off", "None", ""):
            assert c.post("/nodes/register", json={"node_id": "x"}, headers={"Authorization": f"Bearer {value}"}).status_code == 401
        own = pair(c)
        assert c.post("/nodes/register", json={"node_id": "laptop"}, headers=own).status_code == 200
    assert Settings(worker_auth_token=None, dashboard_auth_token="d").worker_auth_token is None


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_dashboard_texts_under_node():
    script = """
const P = require(process.argv[1]), eq = require("assert").strictEqual;
eq(P.hardwareText({ gpus: [{ name: "RTX", vram_mb: 12282 }], ram_gb: 32 }), "RTX, 12 GB; 32 GB memory");
eq(P.hardwareText({ gpus: "x" }), "no hardware reported");
eq(P.loadText(null), ""); eq(P.loadText({}), "");
eq(P.loadText({ gpu_total_mb: 20480, gpu_other_mb: 2048, cpu_percent: 0, waiting: "on battery" }),
  "takes no new work: on battery, 18 GB of 20 GB graphics memory for models, processor 0%");
"""
    file = Path(__file__).parents[1] / "dashboard" / "pairing.js"
    done = subprocess.run(["node", "-e", script, str(file)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert "innerHTML" not in file.read_text(encoding="utf-8")


def test_a_token_is_not_accepted_for_a_second_pc(client):
    """One token for two names would let a PC speak for another."""
    token = pair(client)["Authorization"].removeprefix("Bearer ")
    assert ask(client, "second", token)[1].status_code == 409
