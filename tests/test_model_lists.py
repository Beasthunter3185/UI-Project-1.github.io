"""Model lists: what is accepted, and when a saved list applies."""
import pytest
from conftest import DASH
from test_chain import by_role
from test_cloud_routing import env, get, provider, step  # noqa: F401 (env is a fixture)
from test_hierarchy import dev, pair, post

LEGACY = "meta-llama/llama-3.1-8b-instruct"


def test_lists_refuse_disabled_unknown_and_paid_entries(env):
    _, client, _ = env
    legacy = provider(client, kind="openrouter", default_model=LEGACY, enabled=False)
    paid = provider(client, kind="openrouter", default_model=LEGACY)
    for entry, words in (({"provider_id": legacy}, "disabled"), ({"provider_id": "nope"}, "unknown"),
                         ({"provider_id": paid}, "free"), ({"provider_id": paid, "model": "x/y"}, "free")):
        for call in (lambda m: post(client, role_models=m),
                     lambda m: client.patch("/config", json={"role_models": m}, headers=DASH)):
            reply = call({"tester": [{"provider_id": "ollama"}, entry]})
            assert reply.status_code == 422 and words in reply.text and "tester model 2" in reply.text
    assert post(client, role_models={"tester": [{"provider_id": paid, "model": "x/y:free"}]}).status_code == 201
    assert get(client, "/config")["settings"]["role_models"] == {}


@pytest.mark.parametrize("body", [
    {"role_models": {"tester": []}}, {"role_models": {"planner": [{"provider_id": "ollama"}]}},
    {"role_models": {"tester": [{"provider_id": "ollama"}] * 2}},
    {"role_models": {"tester": [{"provider_id": "ollama", "model": "../x y"}]}},
    {"role_models": {"tester": [{"provider_id": "ollama"}]}, "role_routing": {"tester": {}}},
    {"spec": {"role_models": {}}}])
def test_malformed_lists_are_refused(env, body):
    _, client, _ = env
    assert post(client, **body).status_code == 422


def test_saved_lists_apply_only_where_the_request_is_silent(env):
    app, client, cloud = env
    a, b = pair(client)
    saved = {"role_models": {"developer": [{"provider_id": a}], "tester": [{"provider_id": b}]}}
    assert client.patch("/config", json=saved, headers=DASH).status_code == 200
    silent = post(client).json()
    assert dev(client, silent["run_id"])["provider_id"] == a
    step(app)
    assert by_role(client, silent["run_id"], "tester")[0]["provider_id"] == b
    local = post(client, preferred_backend="ollama").json()  # What older clients send.
    assert dev(client, local["run_id"])["provider_id"] is None and "role_models" not in local["spec"]
    routed = post(client, role_routing={"developer": {"provider_id": b}}).json()
    assert dev(client, routed["run_id"])["provider_id"] == b
    # A later change of the settings does not reach a run that exists.
    client.patch("/config", json={"role_models": {"tester": []}}, headers=DASH)
    assert get(client, f"/runs/{silent['run_id']}")["spec"]["role_models"]["tester"][0]["provider_id"] == b


def test_a_saved_list_that_went_bad_is_not_replaced_silently(env):
    _, client, _ = env
    a = provider(client)
    client.patch("/config", json={"role_models": {"developer": [{"provider_id": a}]}}, headers=DASH)
    client.patch(f"/providers/{a}", json={"enabled": False}, headers=DASH)
    reply = post(client)
    assert reply.status_code == 422 and "developer" in reply.text
    assert get(client, "/runs") == [] and "disabled" in get(client, "/config")["warnings"][0]


def test_repo_rules_apply_to_every_entry(env):
    _, client, _ = env
    a = provider(client)
    repo = client.post("/repos", json={"name": "r", "root_path": "r"}, headers=DASH).json()["repo_id"]
    base = {"repo_id": repo, "stop_hook_policy": {"checks": [{"name": "pytest"}]}}
    for role, words in (("developer", "local worker"), ("tester", "allow_cloud_review")):
        reply = post(client, **base, role_models={role: [{"provider_id": "ollama"}, {"provider_id": a}]})
        assert reply.status_code == 422 and words in reply.text
    # A saved list may hold cloud entries: a repo run skips those it may not use.
    client.patch("/config", json={"role_models": {"developer": [
        {"provider_id": a}, {"provider_id": "ollama", "model": "qwen"}]}}, headers=DASH)
    run_id = post(client, **base).json()["run_id"]
    assert (dev(client, run_id)["provider_id"], dev(client, run_id)["model"]) == (None, "qwen")
