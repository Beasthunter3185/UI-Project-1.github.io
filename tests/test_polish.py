import asyncio
import contextlib
import json
import logging
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from conftest import DASH, WORKER
from test_swarm_closeout import claim, finish, pair, worker_api
from test_swarm_loop import FakeRunner, add_task, enable, work, worker_settings

from coordinator.config import Settings
from coordinator.main import create_app
from coordinator.stream import Broker
from worker_node.executor import Executor
from worker_node.jobs import Jobs

KEY = "sk-test-SUPERSECRET-9876"


@contextlib.contextmanager
def serve(app):
    """A real server: endless streams need real disconnects."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning",
                                           timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


def wait_for(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def read_until(lines, names):
    seen, name = {}, None
    for line in lines:
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: ") and name:
            seen[name] = json.loads(line[6:])
            if names <= seen.keys():
                return seen
    raise AssertionError(f"stream ended with only {set(seen)}")


def test_sse_broadcasts_and_cleans_up(app, tmp_path):
    names = {"node.updated", "run.stage_changed", "task.completed", "artifact.ingested"}
    with serve(app) as base, httpx.Client(base_url=base, timeout=10) as http:
        assert http.get("/events/stream", headers=WORKER).status_code == 403
        assert http.get("/events/stream").status_code == 401
        with http.stream("GET", "/events/stream", headers=DASH) as first:
            assert first.headers["content-type"].startswith("text/event-stream")
            assert first.headers["cache-control"] == "no-cache"
            assert first.headers["x-accel-buffering"] == "no"
            lines = first.iter_lines()
            assert next(lines) == ": connected"
            with http.stream("GET", "/events/stream", headers=DASH) as second:
                other = second.iter_lines()
                assert next(other) == ": connected"
                assert len(app.state.broker.clients) == 2
                run_id = http.post("/runs", json={"topic": "r"}, headers=DASH).json()["run_id"]
                enable(http)
                add_task(http, run_id)
                claimed = claim(http)
                proof = {**WORKER, "X-Node-Id": "pc", "X-Task-Id": claimed["task"]["task_id"],
                         "X-Lease-Id": claimed["lease"]["lease_id"]}
                assert http.post(f"/runs/{run_id}/artifacts?role=worker&filename=a.txt",
                                 content=b"x", headers=proof).status_code == 201
                finish(http, claimed)
                for stream in (lines, other):
                    seen = read_until(stream, names)
                    assert seen["task.completed"]["status"] == "done"
                    assert claimed["lease"]["lease_id"] not in json.dumps(seen)
            wait_for(lambda: len(app.state.broker.clients) == 1)
        wait_for(lambda: not app.state.broker.clients)
        assert app.state.broker._pump_task is None


def test_slow_subscriber_is_ended(app):
    async def go():
        broker = Broker(app.state.db)
        queue = await broker.subscribe()
        for _ in range(queue.maxsize + 1):
            broker.publish(("node.updated", {}))
        assert not broker.clients
        items = [queue.get_nowait() for _ in range(queue.qsize())]
        broker.close()
        return items[-1]

    assert asyncio.run(go()) is None


def review_elsewhere(app, tmp_path, runner, tweak=None):
    """Run the claimed review on a second PC with an empty output directory."""
    async def go():
        api = worker_api(app)
        api.node_id = "pc2"
        if tweak:
            tweak(api)
        jobs = Jobs(60)
        jobs.compute_enabled = True
        claimed = await api.claim()
        job = jobs.add(claimed.lease.lease_id, claimed.task.task_id, time.monotonic())
        settings = worker_settings(tmp_path / "pc2")
        await Executor(api, jobs, runner, settings).run(job, claimed.task,
                                                        claimed.review_input)
        await api.aclose()
        return claimed

    return asyncio.run(go())


class Recording(FakeRunner):
    def __init__(self, reply):
        super().__init__(reply)
        self.prompts = []

    async def generate(self, prompt, model, check):
        self.prompts.append(prompt)
        return await super().generate(prompt, model, check)


def second_pc(client):
    client.post("/nodes/register", json={"node_id": "pc2"}, headers=WORKER)
    client.post("/nodes/pc2/compute", json={"enabled": True}, headers=DASH)


def test_reviewer_downloads_parent_output(client, app, tmp_path):
    run_id, parent, review = pair(client)
    work(app, tmp_path, reply="the draft")
    second_pc(client)
    runner = Recording("fine\nVERDICT: PASS")
    claimed = review_elsewhere(app, tmp_path, runner)
    assert "Work to review:\nthe draft" in runner.prompts[0]
    assert client.get(f"/tasks/{review}", headers=DASH).json()["status"] == "done"
    url = f"/runs/{run_id}/artifacts/{claimed.review_input.artifact_id}/download"
    spent = {**WORKER, "X-Node-Id": "pc2", "X-Task-Id": review,
             "X-Lease-Id": claimed.lease.lease_id}
    assert client.get(url, headers=spent).status_code == 409  # Lease is over.
    assert client.get(url, headers=WORKER).status_code == 403


@pytest.mark.parametrize("problem", ["hash", "size", "missing"])
def test_review_is_not_run_without_valid_input(client, app, tmp_path, monkeypatch,
                                               runs_root, problem):
    run_id, parent, review = pair(client)
    work(app, tmp_path, reply="the draft")
    [artifact] = client.get(f"/runs/{run_id}", headers=DASH).json()["artifacts"]
    if problem == "hash":
        (runs_root / artifact["rel_path"]).write_bytes(b"tampered")
    elif problem == "missing":
        (runs_root / artifact["rel_path"]).unlink()
    else:
        monkeypatch.setattr("worker_node.client.MAX_ARTIFACT_BYTES", 3)
    second_pc(client)
    runner = Recording("VERDICT: PASS")
    review_elsewhere(app, tmp_path, runner)
    task = client.get(f"/tasks/{review}", headers=DASH).json()
    assert runner.prompts == [] and task["status"] == "leased" and task["verdict"] is None


@pytest.fixture
def secure(tmp_path):
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                        master_key=Fernet.generate_key().decode())
    return create_app(settings, db_path=tmp_path / "p.db", runs_root=tmp_path / "r")


def add_provider(client, **extra):
    body = {"label": "Groq", "kind": "groq", "default_model": "llama-3.1-8b", "api_key": KEY,
            "allowed_roles": ["coder"], **extra}
    return client.post("/providers", json=body, headers=DASH)


def stored_bytes(tmp_path):
    return b"".join(p.read_bytes() for p in tmp_path.glob("p.db*"))


def test_provider_crud_never_exposes_key(secure, tmp_path, caplog):
    from fastapi.testclient import TestClient

    caplog.set_level(logging.DEBUG)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200 if len(calls) == 1 else 401, text=f"bad key {KEY}")

    secure.state.provider_transport = httpx.MockTransport(handler)
    with TestClient(secure) as client:
        created = add_provider(client)
        assert created.status_code == 201 and created.json()["key_hint"] == "9876"
        url = f"/providers/{created.json()['provider_id']}"
        replies = [created, client.get("/providers", headers=DASH),
                   client.post(f"{url}/test", headers=DASH),
                   client.post(f"{url}/test", headers=DASH)]
        assert [r.json()["ok"] for r in replies[2:]] == [True, False]
        assert str(calls[0].url) == "https://api.groq.com/openai/v1/models"
        assert calls[0].headers["authorization"] == f"Bearer {KEY}"
        moved = {"base_url": "https://example.com/v1"}
        assert client.patch(url, json=moved, headers=DASH).status_code == 422
        rotated = client.patch(url, json={**moved, "api_key": KEY + "-new2", "enabled": False},
                               headers=DASH)
        assert (rotated.json()["key_hint"], rotated.json()["enabled"]) == ("new2", False)
        replies.append(rotated)
        # Validation errors must not quote what was sent.
        replies += [add_provider(client, kind="nope"), add_provider(client, api_keyy=KEY),
                    add_provider(client, base_url=f"https://u:{KEY}@x.com"),
                    add_provider(client, api_key=KEY + " x"),
                    add_provider(client, kind="openai_compat"),
                    add_provider(client, base_url="http://example.com")]
        assert [r.status_code for r in replies[5:]] == [422] * 6
        assert add_provider(client, kind="openai_compat",
                            base_url="http://100.100.1.2:8080/v1").status_code == 201
        assert client.get("/providers", headers=WORKER).status_code == 403
        deleted = client.delete(url, headers=DASH)
        assert deleted.status_code == 200 and deleted.json()["stored_key_deleted"] is True
        replies.append(deleted)  # Checked below: the response must not carry the key.
        assert client.delete(url, headers=DASH).status_code == 404
    for text in [r.text for r in replies] + [caplog.text]:
        assert KEY not in text and "api_key_enc" not in text
    assert KEY.encode() not in stored_bytes(tmp_path)


@pytest.mark.parametrize("master", [None, "not-a-fernet-key"])
def test_provider_needs_master_key(tmp_path, master):
    from fastapi.testclient import TestClient

    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                        master_key=master)
    app = create_app(settings, db_path=tmp_path / "p.db", runs_root=tmp_path / "r")
    with TestClient(app) as client:
        response = add_provider(client)
        assert response.status_code == 503 and "COORDINATOR_MASTER_KEY" in response.text
        assert client.get("/providers", headers=DASH).json() == []
    assert KEY.encode() not in stored_bytes(tmp_path)
