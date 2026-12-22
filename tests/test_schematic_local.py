"""Schematic replies written by the PC: routing, privacy, fallback and provenance."""
import asyncio
import json
import time

import httpx
import pytest
from conftest import DASH, WORKER
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_schematics import PLAN, call, counts, generate, last, plan_step, planner, session

from coordinator import limits, schematic_planner
from coordinator.usage import Completion, Usage
from worker_node.client import CoordinatorClient
from worker_node.config import WorkerSettings
from worker_node.executor import Executor
from worker_node.jobs import Jobs

PC = {"provider_id": "ollama", "model": "qwen3:8b"}


def pc_on(client, roles=("planner",)):
    client.post("/nodes/register", json={"node_id": "pc"}, headers=WORKER)
    client.post("/nodes/pc/compute", json={"enabled": True}, headers=DASH)
    client.patch("/nodes/pc/roles", json={"roles": list(roles)}, headers=DASH)


def private(client, **extra):
    repo = call(client, "POST", "/repos", {"name": "r", "root_path": "r"}, 201)["repo_id"]
    return session(client, repo_id=repo, **extra)


def claim(client):
    return client.post("/tasks/claim", json={"node_id": "pc"}, headers=WORKER).json()


def answer(client, held, text="Hi", **extra):
    body = {"node_id": "pc", "lease_id": held["lease"]["lease_id"], "text": text, "model": "m", **extra}
    return client.post(f"/tasks/{held['task']['task_id']}/reply", json=body, headers=WORKER)


def work(app, tmp_path, reply, default="llama3.2"):
    """The real worker takes one task. Returns (prompt, model) pairs it asked for."""
    asked = []

    class Runner:
        async def generate(self, prompt, model, check):
            asked.append((prompt, model))
            if isinstance(reply, Exception):
                raise reply
            return reply

    async def go():
        api = CoordinatorClient("http://test", "test-worker", "pc")
        await api.aclose()
        api._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                      headers=WORKER)
        jobs = Jobs(60)
        jobs.compute_enabled = True
        settings = WorkerSettings(coordinator_url="http://test", worker_auth_token="test-worker",
                                  node_id="pc", output_dir=tmp_path / "output", default_model=default)
        found = await api.claim()
        job = jobs.add(found.lease.lease_id, found.task.task_id, time.monotonic())
        await Executor(api, jobs, Runner(), settings).run(
            job, found.task, found.review_input, found.repo, found.schematic_reply)
        await api.aclose()

    asyncio.run(go())
    return asked


def test_the_pc_writes_a_draft_and_nothing_skips_the_approval(env, tmp_path):
    app, client, cloud = env
    pc_on(client)
    planner(client, PC)
    sid = private(client)  # No allow_cloud needed: nothing leaves the PC.
    generate(client, sid, "draft")
    assert plan_step(app) and last(client, sid)["status"] == "pending"
    usage = Usage(input_tokens=9, output_tokens=60, duration_seconds=2, duration_source="backend")
    [(prompt, model)] = work(app, tmp_path, Completion(json.dumps(PLAN), usage))
    assert "CSV export" in prompt and model == "qwen3:8b"
    found = last(client, sid)
    assert (found["status"], found["provider_id"], found["model"], found["node_id"], found["fallbacks"]) \
        == ("done", "ollama", "qwen3:8b", "pc", [])
    assert (found["input_tokens"], found["output_tokens"]) == (9, 60)
    detail = get(client, f"/schematics/{sid}")
    assert (detail["status"], detail["latest_version"], detail["draft"]["author"]) == ("open", 2, "planner")
    assert counts(app) == (0, 1, 0) and cloud.requests == []
    assert not (tmp_path / "output").exists()  # The chat is not copied to a file.
    assert get(client, "/action-items") == []


def test_freeze_and_alerts_still_decide_after_a_local_draft(env, tmp_path):
    app, client, _ = env
    pc_on(client)
    planner(client, PC)
    sid = session(client)
    generate(client, sid, "draft"), plan_step(app)
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 1}, 409)  # Still being written.
    work(app, tmp_path, json.dumps(PLAN))
    call(client, "POST", f"/schematics/{sid}/hand-off", {}, 409)  # Not frozen.
    call(client, "POST", f"/schematics/{sid}/freeze", {"version": 2}, 200)
    done = call(client, "POST", f"/schematics/{sid}/hand-off", {}, 201)
    assert done["loop_schema_status"] == "pending" and get(client, f"/runs/{done['run_id']}")["tasks"] == []
    assert [i["trigger"] for i in get(client, "/action-items")] == ["schema_needs_approval"]


@pytest.mark.parametrize("roles", [None, (), ("developer",)])
def test_the_pc_must_be_on_and_approved_for_planner(env, roles):
    _, client, _ = env
    _ = roles is None or pc_on(client, roles)
    planner(client, PC)
    assert "approved for the planner role" in generate(client, session(client), code=422)["detail"]


def test_a_private_chat_never_falls_through_to_the_cloud(env, tmp_path):
    app, client, cloud = env
    pc_on(client)
    pid = provider(client)
    planner(client, {"provider_id": pid}, PC, {"provider_id": pid, "model": "other"})
    sid = private(client)
    generate(client, sid), plan_step(app)
    assert claim(client)["schematic_reply"] is True  # The first, cloud, entry was passed over.
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    plan_step(app)
    found = last(client, sid)
    assert found["status"] == "failed" and cloud.requests == []
    reasons = [f["reason"] for f in found["fallbacks"]]
    assert "allow_cloud" in reasons[0] and "switched off" in reasons[1] and "allow_cloud" in reasons[2]
    with app.state.db.transaction() as conn:  # The same list may use the cloud with consent.
        conn.execute("UPDATE schematic_sessions SET allow_cloud = 1")
    generate(client, sid), plan_step(app)
    assert last(client, sid)["provider_id"] == pid and len(cloud.requests) == 1


@pytest.mark.parametrize("reply, words", [
    (RuntimeError("model not found"), "model not found"), ("  ", "empty"),
    (Completion('{"parts": [', truncated=True), "cut off")])
def test_the_next_entry_answers_when_the_pc_cannot(env, tmp_path, reply, words):
    app, client, cloud = env
    pc_on(client)
    pid = provider(client)
    planner(client, PC, {"provider_id": pid})
    sid = session(client)
    generate(client, sid, "draft"), plan_step(app)
    work(app, tmp_path, reply)
    cloud.script = [json.dumps(PLAN)]
    assert plan_step(app)
    found = last(client, sid)
    assert (found["status"], found["provider_id"], found["node_id"]) == ("done", pid, None)
    [passed] = found["fallbacks"]
    assert (passed["provider_id"], passed["model"]) == ("ollama", "qwen3:8b") and words in passed["reason"]
    assert get(client, "/action-items") == [] and claim(client)["task"] is None


def test_an_older_worker_that_never_replies_does_not_hang_the_session(env):
    app, client, _ = env
    pc_on(client)
    planner(client, PC)
    sid = session(client)
    generate(client, sid), plan_step(app)
    held = claim(client)
    for stage in ("ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"):
        body = {"node_id": "pc", "lease_id": held["lease"]["lease_id"], "to_stage": stage}
        assert client.post(f"/tasks/{held['task']['task_id']}/advance", json=body, headers=WORKER).is_success
    plan_step(app)
    assert last(client, sid)["status"] == "failed" and "may need an update" in last(client, sid)["reason"]


def test_a_reply_needs_the_live_lease_of_a_reply_task(env):
    app, client, _ = env
    pc_on(client, ("planner", "developer"))
    planner(client, PC)
    sid = session(client)
    generate(client, sid), plan_step(app)
    held = claim(client)
    assert answer(client, {**held, "lease": {"lease_id": "wrong"}}).status_code == 409
    path = f"/tasks/{held['task']['task_id']}/reply"
    assert client.post(path, json={}, headers=DASH).status_code in (401, 403)
    assert answer(client, held).status_code == 200 and answer(client, held, "Again").status_code == 409
    assert last(client, sid)["content"] == "Hi"
    call(client, "POST", "/tasks", {"topic": "t", "payload": {"prompt": "p"}, "role": "planner"}, 201)
    other = claim(client)
    assert other["schematic_reply"] is False and answer(client, other).status_code == 409


def test_one_planner_slot_covers_the_pc_and_the_cloud(env):
    app, client, cloud = env
    pc_on(client)
    planner(client, PC)
    first, second = session(client), session(client)
    generate(client, first), plan_step(app)
    generate(client, second), plan_step(app)

    def used():
        with app.state.db.transaction() as conn:
            return limits.pool_usage(conn)["planner"]["in_use"]

    assert used() == 0  # Waiting for the PC holds nothing.
    held = claim(client)
    assert used() == 1 and claim(client)["task"] is None
    generate(client, session(client))
    with app.state.db.transaction() as conn:
        assert schematic_planner._claim(conn) is None  # Full.
    answer(client, held)
    assert used() == 0 and claim(client)["task"] is not None


def test_a_restart_keeps_what_the_pc_is_writing(env):
    app, client, _ = env
    pc_on(client)
    planner(client, PC)
    sid = session(client)
    generate(client, sid), plan_step(app)
    held = claim(client)
    with app.state.db.transaction() as conn:
        schematic_planner.fail_interrupted(conn)
    assert answer(client, held).is_success and last(client, sid)["status"] == "done"


def test_paid_and_disabled_openrouter_rows_stay_out(env, tmp_path):
    app, client, cloud = env
    pc_on(client)
    legacy = provider(client, kind="openrouter", default_model="old/paid")
    free = provider(client, kind="openrouter", default_model="x/y:free")
    for bad in ({"provider_id": legacy}, {"provider_id": free, "model": "x/paid"}):
        call(client, "PATCH", "/config", {"role_models": {"planner": [PC, bad]}}, 422)
    planner(client, PC, {"provider_id": free})
    client.patch(f"/providers/{free}", json={"enabled": False}, headers=DASH)  # After it was saved.
    client.patch(f"/providers/{legacy}", json={"enabled": False}, headers=DASH)
    sid = session(client)
    generate(client, sid), plan_step(app)
    work(app, tmp_path, "")
    plan_step(app)
    assert last(client, sid)["status"] == "failed" and cloud.requests == []
    assert "disabled" in last(client, sid)["fallbacks"][1]["reason"]


def test_ollama_cloud_models_are_refused_on_both_sides(env, tmp_path):
    app, client, _ = env
    pc_on(client)
    for name in ("gpt-oss:120b-cloud", "kimi-k2:cloud"):
        reply = call(client, "PATCH", "/config", {"role_models": {"planner": [{**PC, "model": name}]}}, 422)
        assert "not on the PC" in reply["detail"]
    planner(client, {"provider_id": "ollama"})  # Whatever the PC's own default is.
    sid = session(client)
    generate(client, sid), plan_step(app)
    assert work(app, tmp_path, "x", default="gpt-oss:120b-cloud") == []
    plan_step(app)
    assert last(client, sid)["status"] == "failed" and "-cloud" in last(client, sid)["reason"]
