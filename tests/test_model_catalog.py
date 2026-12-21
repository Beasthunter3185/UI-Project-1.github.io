"""Live model discovery (GET /providers/{id}/models) and upstream error snippets."""
import logging

import httpx
from conftest import DASH
from test_cloud_routing import KEY, add, env, get, provider, run, step  # noqa: F401

from coordinator import model_catalog, runtime_keys

GEMINI = {"models": [
    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-live-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
    {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/imagen-4.0", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/veo-3.0", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/aqa", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-2.5-flash-preview-tts",
     "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemma-3-27b-it", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/no-methods"},
]}
GROQ = {"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "llama-3.1-8b-instant"},
                 {"id": "meta-llama/llama-guard-4-12b"}, {"id": "whisper-large-v3"},
                 {"id": "playai-tts"}, {"id": "openai/gpt-oss-20b"},
                 {"id": "retired-model", "active": False}]}
OPENROUTER = {"data": [
    {"id": "meta-llama/llama-3.1-8b-instruct", "architecture": {"output_modalities": ["text"]}},
    {"id": "google/gemini-2.5-flash", "architecture": {"output_modalities": ["text"]}},
    {"id": "black-forest/flux", "architecture": {"output_modalities": ["image"]}}]}


def serve(app, payload, status=200):
    """Install a fake provider that records requests and replies with `payload`."""
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json=payload)

    app.state.provider_transport = httpx.MockTransport(handler)
    return calls


def models(client, pid, query=""):
    return client.get(f"/providers/{pid}/models{query}", headers=DASH)


def test_gemini_keeps_only_generate_content_chat_models(env):
    app, client, _ = env
    pid = provider(client, kind="gemini", default_model="gemini-2.5-flash")
    calls = serve(app, GEMINI)
    response = models(client, pid)
    body = response.json()
    assert body["models"] == ["gemini-2.5-flash", "gemini-2.5-pro", "gemma-3-27b-it"]
    assert (body["kind"], body["cached"], body["warnings"]) == ("gemini", False, [])
    assert body["default_model"] == "gemini-2.5-flash" and body["fetched_at"] > 0
    assert calls[0].headers["x-goog-api-key"] == KEY
    assert KEY not in response.text


def test_groq_drops_guard_whisper_tts_and_inactive_models(env):
    app, client, _ = env
    pid = provider(client)  # groq, default llama-3.1-8b (not in the live list)
    serve(app, GROQ)
    body = models(client, pid).json()
    assert body["models"] == ["llama-3.1-8b-instant", "llama-3.3-70b-versatile",
                              "openai/gpt-oss-20b"]
    # A default the provider no longer serves is called out.
    assert any("llama-3.1-8b" in w and "live catalog" in w for w in body["warnings"])


def test_openrouter_text_only_with_search_and_limit(env):
    app, client, _ = env
    pid = provider(client, kind="openrouter", default_model="google/gemini-2.5-flash")
    serve(app, OPENROUTER)
    assert models(client, pid).json()["models"] == [
        "google/gemini-2.5-flash", "meta-llama/llama-3.1-8b-instruct"]
    assert models(client, pid, "?q=LLAMA").json()["models"] == ["meta-llama/llama-3.1-8b-instruct"]
    assert len(models(client, pid, "?limit=1").json()["models"]) == 1
    assert models(client, pid, "?limit=0").status_code == 422


def test_cache_ttl_and_refresh(env):
    app, client, _ = env
    pid = provider(client)
    calls = serve(app, GROQ)
    assert models(client, pid).json()["cached"] is False
    again = models(client, pid).json()
    assert again["cached"] is True and len(calls) == 1
    assert models(client, pid, "?refresh=true").json()["cached"] is False
    assert len(calls) == 2
    app.state.model_cache.ttl = 0  # Everything is now expired.
    assert models(client, pid).json()["cached"] is False
    assert len(calls) == 3


def test_failed_refresh_serves_last_list_or_a_safe_502(env):
    app, client, _ = env
    pid = provider(client)
    serve(app, {"error": f"bad key {KEY}"}, status=401)
    down = models(client, pid)
    assert down.status_code == 502 and "HTTP 401" in down.text and KEY not in down.text
    serve(app, GROQ)
    models(client, pid)
    serve(app, {}, status=503)
    stale = models(client, pid, "?refresh=true").json()
    assert stale["cached"] is True and stale["models"]
    assert any("last successful" in w for w in stale["warnings"])


def test_auth_unknown_provider_and_missing_key(env):
    app, client, _ = env
    pid = provider(client)
    assert client.get(f"/providers/{pid}/models").status_code in (401, 403)
    assert models(client, "nope").status_code == 404
    keyless = client.post("/providers", json={"label": "k", "kind": "groq",
                          "default_model": "llama-3.1-8b"}, headers=DASH).json()["provider_id"]
    assert models(client, keyless).status_code == 503  # No key anywhere.


def test_env_key_is_used_when_no_key_is_stored(tmp_path):
    from coordinator.config import Settings
    from coordinator.main import create_app
    from fastapi.testclient import TestClient
    app = create_app(Settings(worker_auth_token="w", dashboard_auth_token="test-dashboard",
                              gemini_api_key="env-gemini-KEY-12345"),
                     db_path=tmp_path / "s.db", runs_root=tmp_path / "r")
    client = TestClient(app)
    pid = client.post("/providers", json={"label": "g", "kind": "gemini",
                      "default_model": "gemini-2.5-flash"}, headers=DASH).json()["provider_id"]
    calls = serve(app, GEMINI)
    response = models(client, pid)
    assert response.status_code == 200 and "env-gemini-KEY-12345" not in response.text
    assert calls[0].headers["x-goog-api-key"] == "env-gemini-KEY-12345"


def test_changed_key_source_does_not_reuse_the_cache(env):
    app, client, _ = env
    pid = provider(client)
    calls = serve(app, GROQ)
    models(client, pid)
    client.put(f"/providers/{pid}/config", json={"api_key": "sk-runtime-0123456789"},
               headers=DASH)
    assert models(client, pid).json()["cached"] is False and len(calls) == 2


def test_snippet_redacts_keys_and_truncates():
    runtime_keys.reset({"groq": "registered-key-ABCDEF"})
    text = ("bad key registered-key-ABCDEF and AIzaSyA1234567890abcdefghijk, "
            "Authorization: Bearer abc.def-123 sk-live-0123456789abcdef\n" + "x" * 500)
    out = runtime_keys.snippet(text)
    for secret in ("registered-key-ABCDEF", "AIzaSyA1234567890", "abc.def-123", "sk-live-0123"):
        assert secret not in out
    assert "[redacted]" in out and len(out) <= 200 and out.endswith("…") and "\n" not in out


def test_400_404_422_reach_the_failure_reason_without_secrets(env, caplog):
    app, client, cloud = env
    caplog.set_level(logging.DEBUG)
    pid = provider(client)
    reasons = {}
    for status, message in ((400, "The model `gemma2-9b-it` has been decommissioned"),
                            (404, "models/gemini-2.0-flash is not found for API version v1beta"),
                            (422, f"bad request using {KEY}")):
        run_id = run(client, provider_id=pid)["run_id"]
        task_id = add(client, run_id).json()["task_id"]
        serve(app, {"error": {"message": message}}, status)
        step(app)
        reasons[status] = task_id
    with app.state.db.transaction() as conn:
        events = " ".join(r["data"] for r in conn.execute(
            "SELECT data FROM events WHERE type = 'task.failed'"))
    assert "HTTP 400: The model `gemma2-9b-it` has been decommissioned" in events
    assert "HTTP 404: models/gemini-2.0-flash is not found" in events
    assert "HTTP 422: bad request using [redacted]" in events
    assert "decommissioned" in caplog.text
    assert KEY not in events and KEY not in caplog.text
    assert all(get(client, f"/tasks/{t}")["status"] == "failed" for t in reasons.values())


def test_other_statuses_stay_status_only(env):
    app, client, cloud = env
    pid = provider(client)
    task_id = add(client, run(client, provider_id=pid)["run_id"]).json()["task_id"]
    cloud.script = [401]  # Cloud's default body quotes the key.
    step(app)
    with app.state.db.transaction() as conn:
        events = " ".join(r["data"] for r in conn.execute("SELECT data FROM events"))
    assert "HTTP 401" in events and "error quoting" not in events


def test_error_detail_handles_plain_text_and_string_errors():
    from coordinator.provider_client import error_detail
    assert error_detail(b'{"error": "no such model"}') == "no such model"
    assert error_detail(b"<html>Not Found</html>") == "<html>Not Found</html>"
    assert error_detail(b"") == "" and isinstance(model_catalog.TTL_SECONDS, int)
