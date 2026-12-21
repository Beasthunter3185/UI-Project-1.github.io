import hashlib
import json

import pytest
from conftest import DASH, WORKER

from coordinator import artifacts


def new_run(client, topic="Hello, World!"):
    response = client.post("/runs", json={"topic": topic, "spec": {"n": 1}, "auto_fan_out": False}, headers=DASH)
    assert response.status_code == 201
    return response.json()


def upload(client, run_id, data=b"data", role="writer", filename="a.txt", headers=DASH):
    return client.post(f"/runs/{run_id}/artifacts", content=data, headers=headers,
                       params={"role": role, "filename": filename})


def leased(client, run_id, role="writer"):
    """A registered, enabled node holding a lease on a task in the run."""
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    client.patch("/nodes/pc/roles", json={"roles": [role]}, headers=DASH)
    client.post("/tasks", json={"topic": "t", "run_id": run_id, "role": role}, headers=DASH)
    claim = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    return {**WORKER, "X-Node-Id": "pc", "X-Task-Id": claim["task"]["task_id"],
            "X-Lease-Id": claim["lease"]["lease_id"]}


def files(root):
    return sorted(p.name for p in root.rglob("*") if p.is_file())


def test_create_list_and_read(client, runs_root):
    run = new_run(client)
    day, folder = run["path"].split("/")
    assert len(day) == 10 and folder == f"hello-world_{run['run_id']}"
    directory = runs_root / run["path"]
    assert json.loads((directory / "spec.json").read_text()) == {"n": 1}
    assert json.loads((directory / "status.json").read_text())["status"] == "open"
    assert (directory / "summary.md").is_file()
    assert client.get("/runs", headers=DASH).json() == [run]
    assert client.get(f"/runs/{run['run_id']}", headers=DASH).json()["artifacts"] == []
    assert client.get("/runs/nope", headers=DASH).status_code == 404
    assert client.post("/runs", json={"topic": "x"}, headers=WORKER).status_code == 403


def test_hostile_topic_stays_inside_root(client, runs_root):
    run = new_run(client, "../../..\\C:\\evil")
    assert (runs_root / run["path"]).resolve().is_relative_to(runs_root.resolve())
    assert run["slug"] == "c-evil"


def test_upload_download_and_overwrite(client, runs_root):
    run = new_run(client)
    first = upload(client, run["run_id"], b"one").json()
    assert first["sha256"] == hashlib.sha256(b"one").hexdigest()
    assert first["path"] == f"{run['path']}/writer/a.txt"
    second = upload(client, run["run_id"], b"second", filename="A.TXT").json()
    assert second["artifact_id"] == first["artifact_id"] and second["filename"] == "a.txt"
    url = f"/runs/{run['run_id']}/artifacts/{first['artifact_id']}/download"
    got = client.get(url, headers=DASH)
    assert got.content == b"second"
    assert got.headers["x-content-sha256"] == second["sha256"]
    assert "attachment" in got.headers["content-disposition"]
    assert client.get(url, headers=WORKER).status_code == 403
    assert len(client.get(f"/runs/{run['run_id']}", headers=DASH).json()["artifacts"]) == 1
    assert not [n for n in files(runs_root) if n.startswith(".tmp")]


@pytest.mark.parametrize("role,filename", [
    ("..", "a"), ("a/b", "a"), ("writer", "../x"), ("writer", "..\\x"), ("writer", ".env"),
    ("writer", "C:x"), ("writer", "a."), ("writer", "nul.txt"), ("con", "a"), ("writer", "a\n"),
])
def test_traversal_rejected(client, runs_root, role, filename):
    run = new_run(client)
    before = files(runs_root)
    assert upload(client, run["run_id"], role=role, filename=filename).status_code == 422
    assert files(runs_root) == before


def test_resolve_inside_rejects_escape(tmp_path):
    for bad in ("..", "a/../..", str(tmp_path.parent), "."):
        with pytest.raises(artifacts.UnsafePath):
            artifacts.resolve_inside(tmp_path, bad)


def test_size_limit_leaves_nothing(client, runs_root, monkeypatch):
    run = new_run(client)
    monkeypatch.setattr(artifacts, "MAX_ARTIFACT_BYTES", 3)
    before = files(runs_root)
    assert upload(client, run["run_id"], b"four").status_code == 413
    assert files(runs_root) == before


def test_worker_upload_needs_live_lease(client):
    run_id = new_run(client)["run_id"]
    assert upload(client, run_id, headers=WORKER).status_code == 422
    proof = leased(client, run_id)
    stored = upload(client, run_id, headers=proof)
    assert stored.status_code == 201 and stored.json()["node_id"] == "pc"
    assert upload(client, run_id, role="coder", headers=proof).status_code == 409
    other = new_run(client)["run_id"]
    assert upload(client, other, headers=proof).status_code == 409
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert upload(client, run_id, headers=proof).status_code == 409


@pytest.mark.parametrize("revoke", [
    "UPDATE nodes SET compute_enabled = 0", "UPDATE leases SET expires_at = 0"])
def test_lease_lost_during_upload_publishes_nothing(client, app, runs_root, monkeypatch, revoke):
    run_id = new_run(client)["run_id"]
    proof = leased(client, run_id)
    real = artifacts.stage_upload

    async def revoking(*args):
        result = await real(*args)
        with app.state.db.transaction() as conn:
            conn.execute(revoke)
        return result

    monkeypatch.setattr(artifacts, "stage_upload", revoking)
    before = files(runs_root)
    assert upload(client, run_id, headers=proof).status_code == 409
    assert files(runs_root) == before
    assert client.get(f"/runs/{run_id}", headers=DASH).json()["artifacts"] == []


def test_auto_fan_out_queues_initial_local_task(client):
    body = {"topic": "Seed me", "preferred_backend": "ollama"}
    run_id = client.post("/runs", json=body, headers=DASH).json()["run_id"]
    tasks = client.get(f"/runs/{run_id}", headers=DASH).json()["tasks"]
    assert len(tasks) == 1
    assert (tasks[0]["role"], tasks[0]["status"], tasks[0]["provider_id"]) == (
        "developer", "queued", None)
    assert tasks[0]["payload"]["prompt"] == "Seed me"


def test_auto_fan_out_can_be_disabled(client):
    body = {"topic": "Empty", "auto_fan_out": False}
    run_id = client.post("/runs", json=body, headers=DASH).json()["run_id"]
    assert client.get(f"/runs/{run_id}", headers=DASH).json()["tasks"] == []
