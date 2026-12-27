"""GET/PATCH /config: what may change, what is only shown, and that no secret gets out."""
import pytest
from conftest import DASH
from test_cloud_routing import KEY, env, get, provider  # noqa: F401 (env is a fixture)

from coordinator import runtime_keys


def patch(client, body):
    return client.patch("/config", json=body, headers=DASH)


def test_defaults_and_partial_updates(env):
    _, client, _ = env
    view = get(client, "/config")
    assert view["settings"] == {
        "role_models": {}, "take_turns": [], "default_max_rounds": None, "default_checks": [],
        "allowed_checks": ["pytest", "node-check", "ruff", "svg-build"],
        "dot_hold_seconds": 30, "dot_decay_seconds": 20,
        "display": view["facts"]["display_defaults"]}
    assert patch(client, {"default_max_rounds": 3, "dot_hold_seconds": 45}).status_code == 200
    assert patch(client, {"allowed_checks": ["pytest"]}).status_code == 200
    settings = get(client, "/config")["settings"]
    assert (settings["default_max_rounds"], settings["dot_hold_seconds"], settings["allowed_checks"]) == (
        3, 45, ["pytest"])
    assert patch(client, {"default_max_rounds": None}).json()["settings"]["default_max_rounds"] is None


def test_one_display_limit_leaves_the_others(env):
    _, client, _ = env
    before = get(client, "/config")["settings"]["display"]
    assert patch(client, {"display": {"run_count": 3}}).status_code == 200
    patch(client, {"display": {"note_days": 30}})
    assert get(client, "/config")["settings"]["display"] == {**before, "run_count": 3, "note_days": 30}


@pytest.mark.parametrize("body", [
    {"api_key": "sk-secret-value-123"}, {"WORKER_ALLOW_CHECKS": "1"}, {"allowed_checks": ["curl sk-secret-value-123"]},
    {"allowed_checks": []}, {"allowed_checks": ["pytest", "pytest"]}, {"default_max_rounds": 0},
    {"dot_hold_seconds": 1e9}, {"display": {"run_count": 0}}, {"display": {"delete": 1}}, {"display": {"run_days": 2.5}}, {"role_models": {"hacker": []}},
    {"role_models": {"tester": [{"provider_id": "ollama", "api_key": "sk-secret-value-123"}]}},
    {"role_models": {"tester": [{"provider_id": "ollama", "base_url": "http://x"}]}},
    {"allowed_checks": ["ruff"], "default_checks": ["pytest"]}])
def test_bad_updates_change_nothing_and_are_not_echoed(env, body):
    _, client, _ = env
    before = get(client, "/config")
    reply = patch(client, body)
    assert reply.status_code == 422 and "sk-secret-value-123" not in reply.text
    assert get(client, "/config") == before


def test_no_key_url_or_hint_is_ever_returned(env):
    app, client, _ = env
    stored = provider(client, base_url="https://llm.example/v1", kind="openai_compat")
    ram = client.post("/providers", json={"label": "r", "kind": "groq", "default_model": "m"},
                      headers=DASH).json()["provider_id"]
    client.put(f"/providers/{ram}/config", json={"api_key": KEY + "-ram"}, headers=DASH)
    reply = client.get("/config", headers=DASH)
    assert KEY not in reply.text and "4321" not in reply.text and "llm.example" not in reply.text
    assert "test-dashboard" not in reply.text and app.state.settings.master_key not in reply.text
    assert {p["provider_id"]: p["key_source"] for p in reply.json()["providers"]} == {
        stored: "stored", ram: "runtime"}
    runtime_keys.clear(ram)
    patch(client, {"role_models": {"tester": [{"provider_id": ram}]}})
    assert get(client, "/config")["warnings"] == ["tester: r has no API key"]


def test_facts_are_honest_and_read_only(env):
    _, client, _ = env
    facts = get(client, "/config")["facts"]
    assert facts["schema_version"] == 26 and "ollama" in facts["capabilities"]["local_planning"]
    assert any("WORKER_ALLOW_CHECKS=1" in line for line in facts["set_on_the_pc"])
    assert patch(client, {"facts": {}}).status_code == 422


def test_allowed_checks_narrow_new_repo_runs(env):
    _, client, _ = env
    repo = client.post("/repos", json={"name": "r", "root_path": "r"}, headers=DASH).json()["repo_id"]
    body = {"topic": "t", "repo_id": repo, "stop_hook_policy": {"checks": [{"name": "ruff"}]}}
    assert client.post("/runs", json=body, headers=DASH).status_code == 201
    patch(client, {"allowed_checks": ["pytest"]})
    reply = client.post("/runs", json=body, headers=DASH)
    assert reply.status_code == 422 and "ruff" in reply.text
