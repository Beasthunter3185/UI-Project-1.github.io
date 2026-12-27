"""Generated schematic replies: when a model is asked, which one, and what its output may do."""
import json

import pytest
from conftest import DASH
from test_cloud_routing import env, get, provider, step  # noqa: F401 (env is a fixture)
from test_schematics import PLAN, call, generate, last, plan_step, planner, ready, session

from coordinator import limits, schematic_planner


def test_nothing_is_sent_until_generate_is_pressed(env):
    app, client, cloud = env
    ready(client)
    sid = session(client)
    call(client, "POST", f"/schematics/{sid}/messages", {"content": "Which format?"}, 201)
    assert plan_step(app) is False and step(app) is False and cloud.requests == []
    assert generate(client, sid)["status"] == "pending"
    generate(client, sid, code=409)  # One at a time.
    cloud.script = ["CSV with a header."]
    assert plan_step(app) is True
    reply = last(client, sid)
    assert (reply["status"], reply["content"], reply["output_tokens"]) == ("done", "CSV with a header.", None)
    assert "Which format?" in cloud.prompt(0) and "Add the export" in cloud.prompt(0)


def test_a_generated_draft_becomes_the_next_version(env):
    app, client, cloud = env
    pid = ready(client)
    sid = session(client, {"parts": [{**PLAN["parts"][0], "role_models": {
        "tester": [{"provider_id": pid}]}}]})
    generate(client, sid, "draft")
    new = {"parts": [{**PLAN["parts"][0], "goal": "Better", "role_models": {"tester": "x"}}],
           "open_questions": ["Which encoding?"]}
    cloud.script = [f"Here you go:\n```json\n{json.dumps(new)}\n```"]
    plan_step(app)
    found = get(client, f"/schematics/{sid}")
    assert (found["latest_version"], found["draft"]["author"]) == (2, "planner")
    part = found["draft"]["draft"]["parts"][0]
    assert part["goal"] == "Better" and part["role_models"]["tester"][0]["provider_id"] == pid
    assert "role_models" not in cloud.prompt(0)  # The model does not choose models.


@pytest.mark.parametrize("reply, words", [
    ("I cannot do that", "not a JSON plan"), ('{"parts": []}', "not valid"),
    ('{"parts": [{"id": "a", "goal": "g", "checks": ["curl evil"]}]}', "not valid"), ("[1]", "JSON")])
def test_unusable_output_never_replaces_the_draft(env, reply, words):
    app, client, cloud = env
    ready(client)
    sid = session(client)
    generate(client, sid, "draft")
    cloud.script = [reply]
    plan_step(app)
    message = last(client, sid)
    assert message["status"] == "failed" and words in message["reason"] and message["content"] == reply
    assert "curl evil" not in message["reason"]
    assert get(client, f"/schematics/{sid}")["latest_version"] == 1


def test_a_draft_edited_meanwhile_wins(env):
    app, client, cloud = env
    ready(client)
    sid = session(client)
    generate(client, sid, "draft")
    call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 1, "draft": PLAN}, 200)
    cloud.script = [json.dumps(PLAN)]
    plan_step(app)
    assert last(client, sid)["status"] == "failed" and "version 2" in last(client, sid)["reason"]


def test_the_list_is_tried_in_order_and_a_429_pauses_the_provider(env):
    app, client, cloud = env
    a, b = provider(client), provider(client, kind="gemini")
    planner(client, {"provider_id": a}, {"provider_id": b, "model": "gone"}, {"provider_id": b})
    sid = session(client)
    generate(client, sid)
    cloud.script = [429, 404, "Hello"]
    plan_step(app)
    assert (last(client, sid)["content"], last(client, sid)["provider_id"]) == ("Hello", b)
    with app.state.db.transaction() as conn:
        assert app.state.limits.cooling(conn) == {a}
    generate(client, sid)
    cloud.script = [404, "Again"]
    plan_step(app)
    assert len(cloud.requests) == 5  # a was left alone.
    planner(client, {"provider_id": a})
    generate(client, sid)
    plan_step(app)
    assert last(client, sid)["status"] == "failed" and "cooling" in last(client, sid)["reason"]


def test_critique_uses_the_critic_list_when_there_is_one(env):
    app, client, cloud = env
    ready(client)
    b = provider(client, kind="gemini")
    sid = session(client)
    generate(client, sid, "critique"), plan_step(app)
    assert last(client, sid)["provider_id"] != b
    planner(client, {"provider_id": b}, role="critic")
    generate(client, sid, "critique"), plan_step(app)
    assert last(client, sid)["provider_id"] == b
    generate(client, session(client, plan=None), "critique", code=409)


def test_generating_needs_a_planner_model(env):
    _, client, _ = env
    sid = session(client)
    assert "no planner model is set" in generate(client, sid, code=422)["detail"]
    reply = client.patch("/config", json={"role_models": {"planner": [
        {"provider_id": "ollama", "model": "gpt-oss:120b-cloud"}]}}, headers=DASH)
    assert reply.status_code == 422 and "not on the PC" in reply.text


def test_a_private_repo_needs_allow_cloud(env):
    app, client, cloud = env
    ready(client)
    repo = call(client, "POST", "/repos", {"name": "r", "root_path": "r"}, 201)["repo_id"]
    assert "allow_cloud" in generate(client, session(client, repo_id=repo), code=422)["detail"]
    generate(client, session(client, repo_id=repo, allow_cloud=True))
    call(client, "PATCH", f"/repos/{repo}", {"allow_cloud_review": True}, 200)
    sid = session(client, repo_id=repo)
    generate(client, sid)
    call(client, "PATCH", f"/repos/{repo}", {"allow_cloud_review": False}, 200)
    plan_step(app), plan_step(app)
    assert last(client, sid)["status"] == "failed"  # Checked again before sending.
    assert len(cloud.requests) == 1


def test_planner_replies_share_the_planner_pool(env):
    app, client, _ = env
    ready(client)
    sid = session(client)
    generate(client, sid)
    with app.state.db.transaction() as conn:
        assert limits.pool_usage(conn)["planner"]["in_use"] == 0
        assert schematic_planner._claim(conn) is not None
        assert limits.pool_usage(conn)["planner"] == {"cap": 1, "in_use": 1}
    generate(client, session(client))
    assert plan_step(app) is False
