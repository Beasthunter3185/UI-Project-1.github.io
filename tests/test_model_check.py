"""Trying a cloud model on fixed reviews before a run depends on it (step 5)."""
import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from fastapi.testclient import TestClient
from test_cloud_routing import KEY, env, provider  # noqa: F401

from coordinator import model_check, model_check_prompts as prompts, providers, runtime_keys

PASS, FAIL = "Fine.\nVERDICT: PASS", "PROBLEMS:\n1. wrong\nVERDICT: FAIL"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    waits, real = [], asyncio.sleep

    async def sleep(seconds, *args):
        waits.append(seconds)
        await real(0)
    monkeypatch.setattr(model_check.asyncio, "sleep", sleep)
    return waits


def check(app, provider_id, model="llama-3.1-8b"):
    with app.state.db.transaction() as conn:
        row = runtime_keys.effective(providers.get_row(conn, provider_id))
    return asyncio.run(model_check.run(row, model, KEY, app.state.limits, app.state.provider_transport))


def test_a_good_model_passes_and_its_reading_size_is_measured(env):  # noqa: F811
    app, client, cloud = env
    cloud.script = [PASS, FAIL, 413, FAIL]  # The largest review is refused, the next one is read.
    found = check(app, provider(client))
    assert found.status == "passed" and found.reason == "this plan does not take longer texts"
    assert found.max_chars == len(prompts.long_review(prompts.SIZES[1])) and found.seconds is not None
    assert KEY not in found.model_dump_json()
    # The same prompt as a real review, and the planted bug is where a cut-off prompt loses it.
    assert "VERDICT: PASS, WARN, FAIL or BLOCK" in cloud.prompt(0)
    long = cloud.prompt(3)
    assert long.count('"""Return a plus b."""\n    return a - b') == 1
    assert long.index('"""Return a plus b."""\n    return a - b') < 2000


@pytest.mark.parametrize("script, why", [
    ([FAIL], "it rejected correct code"), ([PASS, PASS], "it missed a plain bug"),
    ([PASS, "VERDICT: BLOCK"], "it said BLOCK"), (["no line", "still none"], "no verdict"),
    ([404], "HTTP 404"), ([""], "empty")])
def test_a_model_that_cannot_review_fails_with_the_reason(env, script, why):  # noqa: F811
    app, client, cloud = env
    cloud.script = list(script)
    found = check(app, provider(client))
    assert found.status == "failed" and why in found.reason and found.max_chars is None
    assert len(cloud.requests) == len(script) and KEY not in found.reason  # No requests wasted after that.


def test_a_model_that_only_manages_short_reviews_still_passes(env):  # noqa: F811
    app, client, cloud = env
    cloud.script = [PASS, FAIL, PASS, PASS, PASS]
    found = check(app, provider(client))
    assert found.status == "passed" and found.max_chars < 5000 and "missed the bug in a longer" in found.reason


def test_a_busy_provider_is_waited_for_and_never_counts_against_the_model(env, no_waiting, monkeypatch):  # noqa: F811
    app, client, cloud = env
    pid, clock = provider(client), [time.time()]
    monkeypatch.setattr(model_check.time, "time", lambda: clock[0])

    async def sleep(seconds):
        no_waiting.append(seconds)
        clock[0] += seconds
    monkeypatch.setattr(model_check.asyncio, "sleep", sleep)
    cloud.script = [PASS, 429, FAIL, FAIL]
    assert check(app, pid).status == "passed" and 29 < no_waiting[0] < 31
    cloud.script = [429] * 20
    with pytest.raises(model_check.Unfinished):
        check(app, pid)
    clock[0] += 5000
    cloud.script = ["down"] * 3
    with pytest.raises(model_check.Unfinished):
        check(app, pid)
    cloud.script = [401]
    with pytest.raises(model_check.Unfinished, match="check the API key"):
        check(app, pid)


def wait_for(client, status):
    for _ in range(200):
        found = client.get("/model-checks", headers=DASH).json()
        if found and not found[0]["running"]:
            assert found[0]["status"] == status, found
            return found[0]
        time.sleep(0.02)
    raise AssertionError(found)


def test_the_route_runs_it_and_keeps_the_result(env):  # noqa: F811
    app, _, cloud = env
    with TestClient(app) as client:
        pid = provider(client, enabled=False)  # Before anything may use it.
        url = f"/providers/{pid}/try"
        assert client.post(url, json={}, headers=WORKER).status_code == 403
        assert client.get("/model-checks", headers=WORKER).status_code == 403
        assert client.post("/providers/none/try", json={}, headers=DASH).status_code == 404
        assert client.post(url, json={"model": "../x y"}, headers=DASH).status_code == 422
        cloud.script = ["down"] * 3
        assert client.post(url, json={}, headers=DASH).status_code == 202
        assert "ConnectError" in wait_for(client, "untested")["unfinished"]
        cloud.script = [PASS, FAIL, FAIL]
        client.post(url, json={}, headers=DASH)
        good = wait_for(client, "passed")
        assert good["max_chars"] > 60_000 and good["unfinished"] == ""
        cloud.script = ["down"] * 3  # A later try that fails to finish leaves the result.
        client.post(url, json={}, headers=DASH)
        again = wait_for(client, "passed")
        assert again["checked_at"] == good["checked_at"] and again["unfinished"]
        # Another address is another service.
        client.patch(f"/providers/{pid}", json={"base_url": "https://other.example/v1", "api_key": KEY}, headers=DASH)
        assert wait_for(client, "untested")["checked_at"] is None
        client.delete(f"/providers/{pid}", headers=DASH)
        with app.state.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM model_checks").fetchone()[0] == 0


def test_a_paid_openrouter_model_is_refused_and_one_check_runs_at_a_time(env):  # noqa: F811
    app, client, cloud = env
    pid = provider(client, kind="openrouter", default_model="vendor/paid")
    assert client.post(f"/providers/{pid}/try", json={}, headers=DASH).status_code == 422
    assert not cloud.requests
    app.state.model_checks._tasks[(pid, "x:free")] = None
    assert client.post(f"/providers/{pid}/try", json={"model": "y:free"}, headers=DASH).status_code == 409


def test_a_saved_list_warns_about_reviewers_that_were_not_tried(env):  # noqa: F811
    app, client, cloud = env
    pid = provider(client)

    def save():
        entry = [{"provider_id": pid}]
        return client.patch("/config", json={"role_models": {"tester": entry, "planner": entry}}, headers=DASH).json()["warnings"]
    assert save() == ["tester: p, llama-3.1-8b has not been tested"]
    for script, want in (([FAIL], ["tester: p, llama-3.1-8b failed its test: it rejected correct code (it said FAIL)"]),
                         ([PASS, FAIL, FAIL], [])):
        cloud.script = list(script)
        found = check(app, pid)
        with app.state.db.transaction() as conn:
            model_check.save(conn, providers.get_row(conn, pid)["base_url"], found)
        assert save() == want


def test_trying_a_model_needs_the_passkey():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
    import signin
    assert signin.needs_passkey("POST", "/providers/x/try", {})


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_page_says_what_was_measured():
    checks = [None, {"running": True}, {"status": "untested", "unfinished": "busy"},
              {"status": "failed", "checked_at": 1e9, "reason": "it missed a plain bug", "unfinished": ""},
              {"status": "passed", "checked_at": 1e9, "reason": "", "unfinished": "", "seconds": 2.5, "max_chars": 24400},
              {"status": "passed", "checked_at": 1e9, "reason": "x", "unfinished": "", "seconds": 2, "max_chars": 900}]
    code = f'const M = require("./dashboard/model-check.js"); console.log(JSON.stringify({json.dumps(checks)}.map(M.words)))'
    out = json.loads(subprocess.run(["node", "-e", code], cwd=Path(__file__).resolve().parents[1],
                                    capture_output=True, text=True, check=True).stdout)
    assert out[0] == ["Not tried yet.", "muted", "Try this model"] and out[1][2] == "" and "busy" in out[2][0]
    assert out[3][1] == "err" and "it missed a plain bug" in out[3][0]
    assert "2.5 s per answer, reads up to about 6k tokens." in out[4][0] and "only short reviews (x)" in out[5][0]
