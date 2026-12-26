"""Removing nodes, saying when Ollama is closed, and grouping a run into parts."""
import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DASH

from test_enroll import pair
from test_swarm_loop import FakeRunner, worker_settings
from worker_node.agent import Agent
from worker_node.runner import RunnerError

ROOT = Path(__file__).resolve().parents[1]


def names(client):
    return [n["node_id"] for n in client.get("/nodes", headers=DASH).json()]


def test_a_removed_node_is_hidden_shut_out_and_can_join_again(client):
    own = pair(client)  # Approved, never connected: offline.
    assert client.post("/nodes/laptop/remove", headers=DASH).status_code == 204
    assert "laptop" not in names(client)
    assert client.post("/nodes/register", json={"node_id": "laptop"}, headers=own).status_code == 401
    pair(client)
    assert "laptop" in names(client)


def test_an_online_node_must_be_shut_out_first(client):
    own = pair(client)
    client.post("/nodes/register", json={"node_id": "laptop"}, headers=own)
    assert client.post("/nodes/laptop/remove", headers=DASH).status_code == 409
    assert client.post("/nodes/laptop/remove", headers=own).status_code == 401  # Dashboard only.
    client.post("/nodes/laptop/withdraw", headers=DASH)
    assert client.post("/nodes/laptop/remove", headers=DASH).status_code == 204
    assert client.post("/nodes/nobody/remove", headers=DASH).status_code == 404


def test_a_closed_ollama_is_reported(tmp_path):
    class Closed(FakeRunner):
        async def list_models(self):
            raise RunnerError("Ollama unavailable")

    agent = Agent(worker_settings(tmp_path), Closed())
    agent._hardware = {"gpus": []}
    asyncio.run(agent._measure())
    assert agent.load.waiting == "Ollama isn't running"


PARTS = r"""
const assert = require("assert"), P = require("./dashboard/parts.js");
const t = (task_id, role, status, payload = {}, extra = {}) => ({ task_id, role, status, payload, created_at: 1, ...extra });
const parts = P.build([
  t("d2", "developer", "queued", { sub_loop_id: "cli", depends_on: ["core"] }),
  t("d1", "developer", "done", { sub_loop_id: "core" }),
  t("r1", "tester", "leased", {}, { parent_task_id: "d1" })]);
assert.deepEqual(parts.map((p) => [p.id, p.depth, p.state]), [["core", 0, "tester working"], ["cli", 1, "waiting for core"]]);
assert.deepEqual(P.build([t("a", "developer", "done")]).map((p) => [p.id, p.state]), [["main", "done"]]);
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_tasks_are_grouped_into_parts():
    subprocess.run(["node", "-e", PARTS], cwd=ROOT, check=True)
