"""DELETE /providers/{id}: reports which credentials went away and which did not."""
from conftest import DASH
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_cloud_routing import KEY, env, provider  # noqa: F401
from test_provider_config import RUNTIME, config, keyless

from coordinator.config import Settings
from coordinator.main import create_app

FLAGS = {"runtime_key_cleared", "stored_key_deleted", "env_backed_unchanged"}


def delete(client, pid):
    return client.delete(f"/providers/{pid}", headers=DASH)


def test_runtime_key_is_cleared_and_leaves_no_ghost(env):
    _, client, _ = env
    pid = keyless(client)
    config(client, pid, api_key=RUNTIME, default_model="runtime-model")
    response = delete(client, pid)
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "runtime_key_cleared": True,
                               "stored_key_deleted": False, "env_backed_unchanged": False}
    assert RUNTIME not in response.text
    assert client.get(f"/providers/{pid}/config", headers=DASH).status_code == 404
    assert pid not in {p["provider_id"] for p in client.get("/providers", headers=DASH).json()}
    from coordinator import runtime_keys
    assert pid not in runtime_keys._store


def test_stored_key_is_reported_and_not_leaked(env):
    _, client, _ = env
    pid = provider(client)  # Created with an api_key: stored encrypted.
    response = delete(client, pid)
    assert response.json()["stored_key_deleted"] is True
    assert response.json()["runtime_key_cleared"] is False
    assert KEY not in response.text and KEY[-4:] not in response.text


def test_env_backed_key_is_reported_unchanged(tmp_path):
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                        master_key=Fernet.generate_key().decode(),
                        gemini_api_key="env-gemini-KEY-12345")
    client = TestClient(create_app(settings, db_path=tmp_path / "s.db", runs_root=tmp_path / "r"))
    pid = client.post("/providers", json={"label": "g", "kind": "gemini",
                      "default_model": "m"}, headers=DASH).json()["provider_id"]
    response = delete(client, pid)
    assert response.json() == {"deleted": True, "runtime_key_cleared": False,
                               "stored_key_deleted": False, "env_backed_unchanged": True}
    assert "env-gemini-KEY" not in response.text
    # The env key still serves a new provider of that kind: it was never ours to delete.
    again = client.post("/providers", json={"label": "g2", "kind": "gemini", "default_model": "m"},
                        headers=DASH).json()["provider_id"]
    assert client.get(f"/providers/{again}/config", headers=DASH).json()["source"] == "env"


def test_runtime_over_env_reports_both_flags(tmp_path):
    settings = Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard",
                        master_key=Fernet.generate_key().decode(),
                        gemini_api_key="env-gemini-KEY-12345")
    client = TestClient(create_app(settings, db_path=tmp_path / "s.db", runs_root=tmp_path / "r"))
    pid = client.post("/providers", json={"label": "g", "kind": "gemini",
                      "default_model": "m"}, headers=DASH).json()["provider_id"]
    config(client, pid, api_key=RUNTIME)
    body = delete(client, pid).json()
    assert body["runtime_key_cleared"] is True and body["env_backed_unchanged"] is True
    assert set(body) == FLAGS | {"deleted"}


def test_unknown_provider_is_404_and_second_delete_too(env):
    _, client, _ = env
    assert delete(client, "nope").status_code == 404
    pid = keyless(client)
    assert delete(client, pid).status_code == 200
    assert delete(client, pid).status_code == 404
