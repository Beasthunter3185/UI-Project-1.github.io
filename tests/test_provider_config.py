"""Runtime (in-memory) provider credentials: set, test, clear, priority and redaction."""
import logging

import httpx
import pytest
from conftest import DASH
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_cloud_routing import KEY, Cloud, env, get, provider, step  # noqa: F401

from coordinator import provider_client, provider_runner
from coordinator.config import Settings
from coordinator.main import create_app

RUNTIME = "sk-runtime-ONLYINMEMORY-9876"


def keyless(client, **extra):
    body = {"label": "k", "kind": "groq", "default_model": "llama-3.1-8b", **extra}
    response = client.post("/providers", json=body, headers=DASH)
    assert response.status_code == 201
    return response.json()["provider_id"]


def config(client, pid, **body):
    return client.put(f"/providers/{pid}/config", json=body, headers=DASH)


def test_set_get_test_and_clear(env):
    app, client, cloud = env
    pid = keyless(client)
    assert get(client, f"/providers/{pid}/config")["source"] == "none"
    put = config(client, pid, api_key=RUNTIME)
    assert put.status_code == 200
    assert (put.json()["configured"], put.json()["source"]) == (True, "runtime")
    # The key and any preview of it never leave the coordinator.
    for text in (put.text, client.get(f"/providers/{pid}/config", headers=DASH).text,
                 client.get("/providers", headers=DASH).text):
        assert RUNTIME not in text and RUNTIME[-4:] not in text
    test = client.post(f"/providers/{pid}/test", headers=DASH).json()
    assert test["ok"] is True
    assert cloud.requests[0].headers["authorization"] == f"Bearer {RUNTIME}"
    assert RUNTIME not in str(test)
    for _ in range(2):  # Idempotent.
        assert client.delete(f"/providers/{pid}/credentials", headers=DASH).status_code == 204
    assert get(client, f"/providers/{pid}/config")["source"] == "none"
    assert client.delete("/providers/nope/credentials", headers=DASH).status_code == 404


def test_clear_can_keep_non_secret_defaults(env):
    app, client, _ = env
    pid = keyless(client)
    assert config(client, pid, api_key=RUNTIME, default_model="llama-3.3-70b",
                  base_url="https://example.test/v1").status_code == 200
    client.delete(f"/providers/{pid}/credentials", headers=DASH)
    kept = get(client, f"/providers/{pid}/config")
    assert (kept["source"], kept["default_model"], kept["runtime_override"]) == (
        "none", "llama-3.3-70b", True)
    assert kept["base_url"] != "https://example.test/v1"  # Only travels with its key.
    client.delete(f"/providers/{pid}/credentials?keep_defaults=false", headers=DASH)
    assert get(client, f"/providers/{pid}/config")["runtime_override"] is False


def test_new_base_url_needs_the_key_in_the_same_request(env):
    app, client, _ = env
    pid = keyless(client)
    assert config(client, pid, base_url="https://example.test/v1").status_code == 422
    assert config(client, pid, api_key="short").status_code == 422
    assert RUNTIME not in config(client, pid, api_key="has space in it").text


def test_runtime_key_beats_stored_key_and_clearing_falls_back(env):
    app, client, cloud = env
    pid = provider(client)  # Stored encrypted with the master key.
    assert get(client, f"/providers/{pid}/config")["source"] == "stored"
    config(client, pid, api_key=RUNTIME)
    assert get(client, f"/providers/{pid}/config")["source"] == "runtime"
    client.post(f"/providers/{pid}/test", headers=DASH)
    assert cloud.requests[-1].headers["authorization"] == f"Bearer {RUNTIME}"
    client.delete(f"/providers/{pid}/credentials", headers=DASH)
    client.post(f"/providers/{pid}/test", headers=DASH)
    assert cloud.requests[-1].headers["authorization"] == f"Bearer {KEY}"


def test_env_default_is_the_last_resort(tmp_path):
    settings = Settings(worker_auth_token="w", dashboard_auth_token="d",
                        gemini_api_key="env-gemini-KEY-12345")
    client = TestClient(create_app(settings, db_path=tmp_path / "s.db",
                                   runs_root=tmp_path / "r"))
    pid = client.post("/providers", json={"label": "g", "kind": "gemini",
                      "default_model": "gemini-test-model"}, headers={"Authorization": "Bearer d"}
                      ).json()["provider_id"]
    got = client.get(f"/providers/{pid}/config", headers={"Authorization": "Bearer d"}).json()
    assert (got["configured"], got["source"]) == (True, "env")


def test_cloud_task_runs_with_a_runtime_key_and_no_master_key(tmp_path, monkeypatch):
    monkeypatch.setattr(provider_client, "BACKOFF_SECONDS", 0)
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard")
    app = create_app(settings, db_path=tmp_path / "s.db", runs_root=tmp_path / "r")
    cloud = Cloud()
    app.state.provider_transport = httpx.MockTransport(cloud)
    client = TestClient(app)
    pid = keyless(client)
    run_id = client.post("/runs", json={"topic": "t", "provider_id": pid, "auto_fan_out": False},
                         headers=DASH).json()["run_id"]
    # Without any key, creating a cloud task is refused.
    body = {"topic": "t", "run_id": run_id, "payload": {"prompt": "hi"}}
    assert client.post("/tasks", json=body, headers=DASH).status_code == 422
    config(client, pid, api_key=RUNTIME, default_model="llama-3.3-70b")
    task = client.post("/tasks", json=body, headers=DASH).json()
    assert task["model"] == "llama-3.3-70b"  # The runtime default applies.
    import asyncio
    assert asyncio.run(provider_runner.run_once(app)) is True
    assert cloud.requests[0].headers["authorization"] == f"Bearer {RUNTIME}"
    assert get(client, f"/tasks/{task['task_id']}")["status"] == "done"


def test_keys_and_auth_headers_are_redacted_from_logs(env, caplog):
    app, client, _ = env
    pid = keyless(client)
    config(client, pid, api_key=RUNTIME)
    caplog.set_level(logging.DEBUG)
    logging.getLogger("anything").error("provider said %s", f"bad key {RUNTIME}")
    logging.getLogger("anything").error("sent Authorization: Bearer sk-other-0123456789")
    logging.getLogger("anything").error("headers x-goog-api-key: AIza-secret-value")
    text = caplog.text
    assert RUNTIME not in text and "sk-other-0123456789" not in text
    assert "AIza-secret-value" not in text and "[redacted]" in text


def test_held_task_when_key_is_cleared_after_creation(env):
    app, client, cloud = env
    pid = keyless(client)
    config(client, pid, api_key=RUNTIME)
    run_id = client.post("/runs", json={"topic": "t", "provider_id": pid, "auto_fan_out": False},
                         headers=DASH).json()["run_id"]
    task = client.post("/tasks", json={"topic": "t", "run_id": run_id,
                       "payload": {"prompt": "hi"}}, headers=DASH).json()
    client.delete(f"/providers/{pid}/credentials", headers=DASH)
    step(app)
    assert get(client, f"/tasks/{task['task_id']}")["status"] == "queued"
    assert cloud.requests == []


def test_openrouter_env_key_is_loaded_and_used(tmp_path, monkeypatch):
    from coordinator.config import load_settings
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "w")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "d")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env-KEY-123456")
    settings = load_settings()
    assert settings.openrouter_api_key == "sk-or-env-KEY-123456"
    assert "sk-or-env-KEY" not in repr(settings)
    app = create_app(settings, db_path=tmp_path / "s.db", runs_root=tmp_path / "r")
    seen = []
    app.state.provider_transport = httpx.MockTransport(
        lambda r: seen.append(r) or httpx.Response(200, json={"data": []}))
    client = TestClient(app)
    pid = client.post("/providers", json={"label": "o", "kind": "openrouter",
                      "default_model": "meta-llama/llama-3.1-8b-instruct"},
                      headers={"Authorization": "Bearer d"}).json()["provider_id"]
    got = client.get(f"/providers/{pid}/config", headers={"Authorization": "Bearer d"}).json()
    assert (got["configured"], got["source"]) == (True, "env")
    assert client.post(f"/providers/{pid}/test", headers={"Authorization": "Bearer d"}
                       ).json()["ok"] is True
    assert seen[0].headers["authorization"] == "Bearer sk-or-env-KEY-123456"
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert load_settings().openrouter_api_key is None
