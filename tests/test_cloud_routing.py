import asyncio
import json
import logging

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from conftest import DASH, WORKER
from test_swarm_loop import FakeRunner, work

from coordinator import provider_client, provider_runner
from coordinator.config import Settings
from coordinator.main import create_app

KEY = "sk-cloud-SUPERSECRET-4321"


class Cloud:
    """A fake provider. Each queued item is a status code or a reply string."""

    def __init__(self):
        self.script, self.requests = [], []

    def __call__(self, request):
        self.requests.append(request)
        item = self.script.pop(0) if self.script else "ok"
        if item == "down":
            raise httpx.ConnectError("refused")
        if isinstance(item, int):
            return httpx.Response(item, text=f"error quoting {KEY}")
        if "generateContent" in str(request.url):
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"text": item}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": item}}]})

    def prompt(self, index):
        return json.loads(self.requests[index].content)["messages"][0]["content"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(provider_client, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(provider_runner, "COOLDOWN_SECONDS", 0)
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                        master_key=Fernet.generate_key().decode())
    app = create_app(settings, db_path=tmp_path / "state.db", runs_root=tmp_path / "runs")
    cloud = Cloud()
    app.state.provider_transport = httpx.MockTransport(cloud)
    # No `with`: the background runner stays off and tests step it themselves.
    return app, TestClient(app), cloud


def provider(client, **extra):
    body = {"label": "p", "kind": "groq", "default_model": "llama-3.1-8b", "api_key": KEY, **extra}
    return client.post("/providers", json=body, headers=DASH).json()["provider_id"]


def run(client, **extra):
    return client.post("/runs", json={"topic": "r", "auto_fan_out": False, **extra}, headers=DASH).json()


def add(client, run_id, **extra):
    body = {"topic": "t", "run_id": run_id, "payload": {"prompt": "write it"}, **extra}
    return client.post("/tasks", json=body, headers=DASH)


def step(app):
    return asyncio.run(provider_runner.run_once(app))


def get(client, path):
    return client.get(path, headers=DASH).json()


def claim_local(client):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()["task"]


def test_roles_and_disabled_providers_are_enforced(env):
    app, client, cloud = env
    limited, off = provider(client, allowed_roles=["coder"]), provider(client, enabled=False)
    run_id = run(client)["run_id"]
    for body in ({"provider_id": limited}, {"provider_id": limited, "role": "critic"},
                 {"provider_id": off}, {"provider_id": "nope"},
                 {"preferred_backend": "gemini"}):
        assert add(client, run_id, **body).status_code == 422, body
    assert client.post("/runs", json={"topic": "r", "provider_id": off},
                       headers=DASH).status_code == 422
    assert add(client, None, provider_id=limited, role="coder").status_code == 422
    task = add(client, run_id, provider_id=limited, role="coder").json()
    assert (task["backend"], task["kind"], task["model"]) == ("groq", "groq", "llama-3.1-8b")
    # Changes after creation hold the task in the queue.
    for change in ({"enabled": False}, {"enabled": True, "allowed_roles": ["writer"]}):
        client.patch(f"/providers/{limited}", json=change, headers=DASH)
        assert step(app) is False and cloud.requests == []
    client.patch(f"/providers/{limited}", json={"allowed_roles": ["coder"]}, headers=DASH)
    assert step(app) is True


def test_local_and_cloud_queues_are_separate(env):
    app, client, cloud = env
    pid = provider(client)
    routed = run(client, provider_id=pid)
    assert (routed["backend"], routed["provider_id"]) == ("groq", pid)
    inherited = add(client, routed["run_id"]).json()
    local = add(client, routed["run_id"], payload={"prompt": "p", "preferred_backend": "ollama"})
    assert local.json()["backend"] == "ollama" and "preferred_backend" not in local.json()["payload"]
    assert claim_local(client)["task_id"] == local.json()["task_id"]
    again = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    assert again["task"] is None  # The cloud task is not offered to workers.
    assert step(app) is True
    assert get(client, f"/tasks/{inherited['task_id']}")["claimed_by"] == "coordinator-cloud"


def test_workers_cannot_use_the_cloud_node(env):
    app, client, _ = env
    run_id = run(client, provider_id=provider(client))["run_id"]
    task_id = add(client, run_id).json()["task_id"]
    step(app)
    cloud_id = {"node_id": "coordinator-cloud"}
    assert client.post("/nodes/register", json=cloud_id, headers=WORKER).status_code == 422
    assert client.post("/tasks/claim", json=cloud_id, headers=WORKER).status_code == 422
    assert client.post(f"/tasks/{task_id}/upload-lease", headers=WORKER,
                       json={**cloud_id, "sha256": "0" * 64}).status_code == 422
    assert client.post("/nodes/coordinator-cloud/heartbeat", json={},
                       headers=WORKER).status_code == 404
    assert get(client, "/nodes") == []


@pytest.mark.parametrize("kind", ["gemini", "groq", "openrouter", "openai_compat"])
def test_cloud_execution_stores_artifact_and_reports(env, tmp_path, kind):
    app, client, cloud = env
    extra = {"base_url": "https://llm.example/v1"} if kind == "openai_compat" else {}
    created = run(client, provider_id=provider(client, kind=kind, **extra))
    run_id = created["run_id"]
    task_id = add(client, run_id).json()["task_id"]
    cloud.script = ["the answer"]
    assert step(app) is True and step(app) is False
    done = get(client, f"/runs/{run_id}")
    assert (done["stage"], done["status"], done["tasks"][0]["verdict"]) == (
        "REACH", "completed", "PASS")
    [artifact] = done["artifacts"]
    stored = json.loads((tmp_path / "runs" / artifact["rel_path"]).read_text())
    assert (stored["task_id"], stored["response"]) == (task_id, "the answer")
    header = "x-goog-api-key" if kind == "gemini" else "authorization"
    assert KEY in cloud.requests[0].headers[header]
    summary = (tmp_path / "runs" / created["run_dir"] / "summary.md").read_text()
    assert "completed" in summary and artifact["sha256"] in summary


def test_review_fail_reworks_parent_across_local_and_cloud(env, tmp_path):
    app, client, cloud = env
    pid = provider(client)
    run_id = run(client)["run_id"]
    claim_local(client)  # Registers the PC; nothing to claim yet.
    parent = add(client, run_id).json()["task_id"]
    review = add(client, run_id, provider_id=pid, parent_task_id=parent,
                 payload={"prompt": "check", "review": True}).json()["task_id"]
    assert step(app) is False  # Waits for the parent.
    work(app, tmp_path, runner=FakeRunner("local draft"))
    cloud.script = ["Weak.\nVERDICT: FAIL"]
    step(app)
    assert "Work to review:\nlocal draft" in cloud.prompt(0)
    reworked = get(client, f"/tasks/{parent}")
    assert reworked["status"] == "queued" and "Weak." in reworked["payload"]["critique"]
    work(app, tmp_path, runner=FakeRunner("better draft"))
    cloud.script = ["Good.\nVERDICT: PASS"]
    step(app)
    assert "better draft" in cloud.prompt(1)
    assert get(client, f"/tasks/{review}")["status"] == "done"
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_cloud_parent_gets_the_critique(env):
    app, client, cloud = env
    run_id = run(client, provider_id=provider(client))["run_id"]
    parent = add(client, run_id).json()["task_id"]
    add(client, run_id, parent_task_id=parent, payload={"prompt": "check", "review": True})
    cloud.script = ["draft", "Too short.\nVERDICT: FAIL", "longer", "VERDICT: PASS"]
    while step(app):
        pass
    assert "Too short." in cloud.prompt(2) and "longer" in cloud.prompt(3)
    assert get(client, f"/runs/{run_id}")["status"] == "completed"


def test_transient_errors_back_off_without_burning_retries(env, monkeypatch):
    app, client, cloud = env
    run_id = run(client, provider_id=provider(client), max_retries=0)["run_id"]
    task_id = add(client, run_id).json()["task_id"]
    cloud.script = [502, 503, "down"]  # A 429 is different: it backs the provider off (test_limits).
    step(app)
    task = get(client, f"/tasks/{task_id}")
    assert len(cloud.requests) == 3 and task["status"] == "queued" and task["verdict"] is None
    cloud.script = [500, "recovered"]
    step(app)
    assert get(client, f"/tasks/{task_id}")["status"] == "done"
    # Three outages in a row cost one attempt, which exhausts max_retries = 0.
    second = add(client, run_id).json()["task_id"]
    cloud.script = [503] * 9
    for expected in ("queued", "queued", "failed"):
        step(app)
        assert get(client, f"/tasks/{second}")["status"] == expected
    assert get(client, f"/runs/{run_id}")["status"] == "needs_review"


def test_cooldown_delays_the_next_try(env, monkeypatch):
    app, client, cloud = env
    monkeypatch.setattr(provider_runner, "COOLDOWN_SECONDS", 60)
    add(client, run(client, provider_id=provider(client))["run_id"])
    cloud.script = [503] * 3
    assert step(app) is True and step(app) is False


def test_retry_after_is_honoured(env, monkeypatch):
    waits = []

    async def record(seconds):
        waits.append(seconds)

    monkeypatch.setattr(provider_client.asyncio, "sleep", record)
    replies = [httpx.Response(503, headers={"retry-after": "7"}),
               httpx.Response(503, headers={"retry-after": "999"}),
               httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})]
    row = {"kind": "groq", "base_url": "https://x"}
    transport = httpx.MockTransport(lambda request: replies.pop(0))
    assert asyncio.run(provider_client.complete(row, "m", "p", KEY, transport)) == "x"
    assert waits == [7, provider_client.MAX_WAIT_SECONDS]
    # A 429 is not retried in-call; it reports Retry-After to the runner instead.
    limited = httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": "7"}))
    with pytest.raises(provider_client.ProviderRateLimited) as caught:
        asyncio.run(provider_client.complete(row, "m", "p", KEY, limited))
    assert caught.value.retry_after == 7 and waits == [7, provider_client.MAX_WAIT_SECONDS]


def test_no_key_anywhere(env, tmp_path, caplog):
    app, client, cloud = env
    caplog.set_level(logging.DEBUG)
    pid = provider(client)
    good = run(client, provider_id=pid)["run_id"]
    add(client, good)
    add(client, run(client, provider_id=pid)["run_id"])
    cloud.script = [f"the key is {KEY}", 401]  # An echoed key, then a rejected one.
    while step(app):
        pass
    runs = get(client, "/runs")
    assert sorted(r["status"] for r in runs) == ["completed", "needs_review"]
    texts = [json.dumps(get(client, f"/runs/{r['run_id']}")) for r in runs]
    texts += [caplog.text, client.get("/providers", headers=DASH).text]
    with app.state.db.transaction() as conn:
        texts += [row["data"] for row in conn.execute("SELECT data FROM events")]
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path.name
    assert all(KEY not in text for text in texts)
    assert any("[redacted]" in p.read_text() for p in tmp_path.rglob("*.json"))


def test_wrong_master_key_holds_without_cost(env):
    app, client, cloud = env
    run_id = run(client, provider_id=provider(client), max_retries=0)["run_id"]
    task_id = add(client, run_id).json()["task_id"]
    object.__setattr__(app.state.settings, "master_key", Fernet.generate_key().decode())
    for _ in range(4):
        step(app)
    assert get(client, f"/tasks/{task_id}")["status"] == "queued" and cloud.requests == []


def test_unexpected_error_cannot_repeat_calls_forever(env, monkeypatch):
    app, client, cloud = env
    run_id = run(client, provider_id=provider(client), max_retries=0)["run_id"]
    task_id = add(client, run_id).json()["task_id"]

    async def broken(*args):
        raise OSError("disk full")

    monkeypatch.setattr(provider_runner, "_store", broken)
    while step(app):
        pass
    assert len(cloud.requests) == provider_runner.OUTAGE_ROUNDS
    assert get(client, f"/tasks/{task_id}")["status"] == "failed"
