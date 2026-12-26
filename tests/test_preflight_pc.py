"""python -m worker_node.preflight: plain pass/warn/fail, read-only, never prints the token."""
import asyncio
import json

import httpx
import pytest

from coordinator.checkup import Status, exit_code, render, verdict
from worker_node import fit, preflight

TOKEN = "test-worker"
LLAMA_INFO = {"general.architecture": "llama", "llama.block_count": 28,
              "llama.attention.head_count": 24, "llama.attention.head_count_kv": 8,
              "llama.embedding_length": 3072}  # llama3.2 3B: 28 layers, 8 KV heads of 128.


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in preflight.ENV_NAMES.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("OLLAMA_CONTEXT_LENGTH", raising=False)
    monkeypatch.setenv("COORDINATOR_URL", "http://coord:8000")
    monkeypatch.setenv("WORKER_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("NODE_ID", "desktop-pc")
    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setenv("WORKER_CONTEXT_TOKENS", "16384")
    return monkeypatch


def fake_ollama(models=("llama3.2:latest",), down=False, info=LLAMA_INFO):
    def handle(request):
        if down:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m, "size": 2 * 1024**3} for m in models]})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.16.0"})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"model_info": info})
        return httpx.Response(404)
    return handle


def checks_for(client, ollama, vram_mb=20_480):
    def route(request):
        if request.url.host == "coord":
            reply = client.request(request.method, request.url.path, headers=dict(request.headers))
            return httpx.Response(reply.status_code, content=reply.content, headers=reply.headers)
        return ollama(request)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
            return await preflight.run_checks(http, vram_mb)
    return {c.name: c for c in asyncio.run(go())}


def test_a_ready_pc_passes_everything_it_checks(env, client):
    found = checks_for(client, fake_ollama())
    assert [c.status for c in found.values()] == ["pass"] * 6 + ["skip"]
    assert "16,384 tokens" in found["Context window"].message
    assert "Repo tasks" in found and found["Repo tasks"].status == Status.SKIP
    text = render("Preflight", list(found.values()))
    assert TOKEN not in text and "Ready: every check passed." in text


def test_nothing_is_registered_or_changed(env, client, app):
    checks_for(client, fake_ollama())
    with app.state.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0] == 0


def test_a_wrong_token_and_a_missing_model_fail_with_a_fix(env, client):
    env.setenv("WORKER_AUTH_TOKEN", "nope-not-it")
    found = checks_for(client, fake_ollama(models=("qwen2.5:7b",)))
    assert found["Worker token"].status == found["Model"].status == Status.FAIL
    assert "ollama pull llama3.2" in found["Model"].fix
    assert exit_code(list(found.values())) == 1
    assert "nope-not-it" not in render("x", list(found.values()), as_json=True)


def test_unreachable_services_skip_what_depends_on_them(env, client):
    env.setenv("COORDINATOR_URL", "http://nowhere:8000")
    found = checks_for(client, fake_ollama(down=True))
    assert found["Coordinator"].status == found["Ollama"].status == Status.FAIL
    assert found["Worker token"].status == found["Model"].status == Status.SKIP
    assert "Tailscale" in found["Coordinator"].fix and "ollama serve" in found["Ollama"].fix


def test_bad_settings_are_named_without_their_values(env, client):
    env.delenv("WORKER_AUTH_TOKEN")
    env.setenv("WORKER_CONTEXT_TOKENS", "100")
    found = checks_for(client, fake_ollama())
    assert list(found) == ["Settings"] and found["Settings"].status == Status.FAIL
    assert "WORKER_CONTEXT_TOKENS" in found["Settings"].message and "WORKER_AUTH_TOKEN" in found["Settings"].message


def test_a_window_too_big_for_the_card_warns_with_a_size_that_fits(env, client):
    env.setenv("WORKER_CONTEXT_TOKENS", "131072")
    found = checks_for(client, fake_ollama(), vram_mb=8_192)
    window = found["Context window"]
    assert window.status == Status.WARN and "CPU" in window.message
    largest = int(window.fix.split("WORKER_CONTEXT_TOKENS to ")[1].split(" ")[0].replace(",", ""))
    per_token = fit.kv_bytes_per_token(LLAMA_INFO)
    assert fit.estimate(2 * 1024**3, per_token, largest, 8_192).fits
    assert not fit.estimate(2 * 1024**3, per_token, largest + 1024, 8_192).fits


def test_leaving_the_window_to_ollama_warns_unless_it_is_set_there(env, client):
    env.delenv("WORKER_CONTEXT_TOKENS")
    assert checks_for(client, fake_ollama())["Context window"].status == Status.WARN
    env.setenv("OLLAMA_CONTEXT_LENGTH", "32768")
    assert checks_for(client, fake_ollama())["Context window"].status == Status.PASS


def test_cloud_models_fail(env, client):
    env.setenv("OLLAMA_MODEL", "gpt-oss:120b-cloud")
    found = checks_for(client, fake_ollama(models=("gpt-oss:120b-cloud",)))
    assert found["Model"].status == Status.FAIL and "leave this PC" in found["Model"].message


def test_repo_folder_checks(env, client, tmp_path):
    root = tmp_path / "repos"
    (root / "demo" / ".git").mkdir(parents=True)
    env.setenv("WORKER_REPOS_ROOT", str(root))
    found = checks_for(client, fake_ollama())
    assert found["Repo folder"].status == Status.PASS and "demo" in found["Repo folder"].message
    assert found["Repo tasks"].status == Status.WARN  # Checks are off.


def test_kv_cache_size():
    assert fit.kv_bytes_per_token(LLAMA_INFO) == 28 * 8 * (128 + 128) * 2
    assert fit.kv_bytes_per_token({"general.architecture": "x"}) is None
    assert fit.kv_bytes_per_token({}) is None


def test_verdict_wording():
    from coordinator.checkup import failed, passed, warned
    assert verdict([passed("a", "")]) == "Ready: every check passed."
    assert verdict([failed("a", ""), warned("b", ""), warned("c", "")]) == \
        "Not ready: 1 problem to fix and 2 warnings."
    assert verdict([failed("a", ""), failed("b", "")]) == "Not ready: 2 problems to fix."
    assert json.loads(render("t", [warned("b", "m", "f")], as_json=True))["ready"] is True
