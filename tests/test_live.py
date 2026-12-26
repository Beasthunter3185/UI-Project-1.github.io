"""The live progress count: who may report it, how it shows and when it fades."""

import asyncio

from coordinator.live import LiveRates

from conftest import DASH, WORKER
from test_swarm_loop import FakeRunner, enable, work


def test_live_progress_needs_the_lease_and_fades(client, monkeypatch):
    enable(client)
    client.post("/tasks", json={"topic": "t", "payload": {"prompt": "p"}}, headers=DASH)
    claim = client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()
    body = {"node_id": "pc", "lease_id": claim["lease"]["lease_id"], "pieces": 40, "seconds": 4}
    path = f"/tasks/{claim['task']['task_id']}/live"
    assert client.post(path, json=body, headers=DASH).status_code in (401, 403)
    assert client.post(path, json={**body, "lease_id": "wrong"}, headers=WORKER).status_code == 409
    assert client.post(path, json=body, headers=WORKER).status_code == 204
    node = client.get("/nodes", headers=DASH).json()[0]
    assert node["live"] == {"pieces": 40, "pieces_per_sec": 10.0}
    rates, clock = LiveRates(), [100.0]
    monkeypatch.setattr("coordinator.live.time.monotonic", lambda: clock[0])
    rates.record("pc", 1, 1)
    clock[0] += 7
    assert rates.read("pc") is None


def test_the_worker_reports_while_a_model_writes(client, app, tmp_path, monkeypatch):
    monkeypatch.setattr("worker_node.live_report.LIVE_SECONDS", 0.01)

    class Slow(FakeRunner):
        streamed = 7

        async def generate(self, prompt, model, check):
            await asyncio.sleep(0.2)
            return await super().generate(prompt, model, check)

    enable(client)
    client.post("/tasks", json={"topic": "t", "payload": {"prompt": "p"}}, headers=DASH)
    work(app, tmp_path, runner=Slow("done"))
    assert app.state.live.read("pc").pieces == 7
