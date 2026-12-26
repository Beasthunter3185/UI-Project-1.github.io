"""Phase 1: the baseline report, the "before it starts" list and the GitHub comparison."""
import asyncio

import httpx
import pytest
from conftest import DASH, WORKER
from repo_helpers import BAD, GOOD, Runner, detail, enable, make_repo, register, repo_run, sh, work

from coordinator import github_ref, preflight
from coordinator.gate_models import CheckResult
from worker_node import baseline as worker_baseline
from worker_node.client import CoordinatorClient

URL = "https://github.com/demo/demo"


@pytest.fixture(autouse=True)
def fresh_cache():
    github_ref._cache.clear()


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repos")  # add() is broken on purpose: its test already fails.


def listed(client, run_id):
    reply = client.get(f"/runs/{run_id}/preflight", headers=DASH)
    assert reply.status_code == 200, reply.text
    return {item["id"]: item for item in reply.json()}


def test_a_failing_start_is_reported_before_any_attempt_is_spent(client, app, tmp_path, repo, monkeypatch):
    enable(client)
    run_id = repo_run(client, register(client, url=URL))
    first = sh(repo, "rev-parse", "main")
    monkeypatch.setattr(github_ref, "latest", lambda owner, name, branch: "f" * 40)

    work(app, tmp_path, Runner(GOOD))
    items = listed(client, run_id)
    assert items["pc"]["level"] == "ok" and "pc" in items["pc"]["title"] and "demo" in items["pc"]["title"]
    assert items["start"]["level"] == "ok" and first[:7] in items["start"]["title"] and "“first”" in items["start"]["title"]
    assert items["tests:pytest"]["level"] == "warn"
    assert "tests/test_calc.py::test_add" in items["tests:pytest"]["title"]
    assert items["github"]["level"] == "warn" and "fffffff" in items["github"]["title"] and "git pull" in items["github"]["detail"]
    developer = detail(client, run_id)["tasks"][0]
    assert (developer["status"], developer["failures"], developer["attempt"]) == ("done", 0, 1)  # Cost nothing.
    assert "test_add" not in str(detail(client, run_id)["artifacts"])  # Names go to the list, not elsewhere.


def test_a_clean_start_that_matches_github_is_all_green(client, app, tmp_path, repo, monkeypatch):
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    sh(repo, "commit", "-q", "-am", "fix add")
    base = sh(repo, "rev-parse", "main")
    enable(client)
    run_id = repo_run(client, register(client, url=URL))
    monkeypatch.setattr(github_ref, "latest", lambda owner, name, branch: base)
    work(app, tmp_path, Runner(GOOD.replace("return a + b", "return a + b  # same")))
    items = listed(client, run_id)
    assert items["tests:pytest"]["level"] == "ok" and items["github"]["level"] == "ok"
    assert all(i["level"] in ("ok", "info") for i in items.values())


def test_a_retry_does_not_report_again(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client))
    runner = Runner(BAD, GOOD)
    work(app, tmp_path, runner)
    work(app, tmp_path, runner)
    with app.state.db.transaction() as conn:
        rows = conn.execute("SELECT run_id, base_sha FROM baselines").fetchall()
        events = conn.execute("SELECT COUNT(*) FROM events WHERE type = 'baseline.recorded'").fetchone()[0]
    assert [tuple(r) for r in rows] == [(run_id, sh(repo, "rev-parse", "main"))] and events == 1


def test_without_a_repo_or_a_github_address(client):
    run_id = client.post("/runs", json={"topic": "plain"}, headers=DASH).json()["run_id"]
    assert client.get(f"/runs/{run_id}/preflight", headers=DASH).json() == []
    assert client.get("/runs/nope/preflight", headers=DASH).status_code == 404
    repo_id = register(client, name="bare", root_path="bare")
    run = repo_run(client, repo_id)
    items = listed(client, run)
    assert items["github"]["level"] == "info" and items["pc"]["level"] in ("info", "fail")
    assert items["start"]["level"] == "info"  # Nothing reported yet.


def test_a_pinned_commit_is_not_compared_with_a_branch(client, repo, monkeypatch):
    called = []
    monkeypatch.setattr(github_ref, "latest", lambda *a: called.append(a))
    enable(client)
    run_id = repo_run(client, register(client, url=URL), base_ref=sh(repo, "rev-parse", "main")[:10])
    listed(client, run_id)
    assert called == [] and "github" not in listed(client, run_id)


def test_the_report_route_checks_the_lease_the_commit_and_the_fields(client, app, tmp_path, repo):
    enable(client)
    run_id = repo_run(client, register(client))
    body = {"node_id": "pc", "lease_id": "x", "base_sha": "a" * 40, "checks": []}
    assert client.post("/tasks/nope/baseline", json=body, headers=WORKER).status_code in (404, 409)
    assert client.post("/tasks/nope/baseline", json={**body, "extra": 1}, headers=WORKER).status_code == 422
    assert client.post("/tasks/nope/baseline", json=body, headers=DASH).status_code in (401, 403)
    work(app, tmp_path, Runner(GOOD))
    task_id = detail(client, run_id)["tasks"][0]["task_id"]
    # The task is finished, so its lease is gone: nobody can add a report any more.
    assert client.post(f"/tasks/{task_id}/baseline", json=body, headers=WORKER).status_code == 409
    from coordinator import baseline, leases
    from coordinator.baseline_models import BaselineReport
    with app.state.db.transaction() as conn:
        task = leases.get_task(conn, task_id)
        with pytest.raises(leases.LeaseError):  # A commit the task did not start from.
            baseline.record(conn, task, BaselineReport(**body))
        assert baseline.read(conn, run_id)["base_sha"] == sh(repo, "rev-parse", "main")


def test_pytest_output_becomes_names_and_one_line():
    out = ("FF.\n=== FAILURES ===\n...\n=== short test summary info ===\n"
           "FAILED tests/test_a.py::test_one - assert 1 == 2\nFAILED tests/test_a.py::test_one - again\n"
           "ERROR tests/test_b.py - ImportError\n=== 2 failed, 1 passed, 1 warning in 0.09s ===\n")
    result = CheckResult(name="pytest", status="failed", exit_code=1, duration_seconds=1, output=out)
    assert worker_baseline.names(result) == ["tests/test_a.py::test_one", "tests/test_b.py"]
    assert worker_baseline.summary(result) == "2 failed, 1 passed, 1 warning in 0.09s"
    ruff = CheckResult(name="ruff", status="failed", exit_code=1, duration_seconds=1, output="FAILED x\nfound 3 errors")
    assert worker_baseline.names(ruff) == [] and worker_baseline.summary(ruff) == "found 3 errors"


def test_an_older_coordinator_without_the_route_is_fine():
    async def go():
        client = CoordinatorClient("http://old", "t", "pc")
        await client.aclose()
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)),
                                         base_url="http://old")
        from coordinator.baseline_models import BaselineReport
        await client.report_baseline("t1", "l1", BaselineReport(node_id="pc", lease_id="l1", base_sha="a" * 40, checks=[]))
        await client.aclose()

    asyncio.run(go())


def test_github_lookup_is_cached_strict_and_quiet(monkeypatch):
    calls = []

    def fake(url, **kw):
        calls.append(url)
        return httpx.Response(200, text="a" * 40 + "\n", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake)
    assert github_ref.latest("demo", "demo", "main") == "a" * 40
    assert github_ref.latest("Demo", "demo", "main") == "a" * 40 and len(calls) == 1  # Cached.
    assert calls[0] == "https://api.github.com/repos/demo/demo/commits/main"
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, text="<html>", request=httpx.Request("GET", "x")))
    assert github_ref.latest("demo", "demo", "other") is None
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("boom")))
    assert github_ref.latest("demo", "demo", "third") is None
    assert github_ref.latest("demo", "demo", "../x") is None
    assert github_ref.owner_and_name("https://github.com/a/b.git") == ("a", "b")
    assert github_ref.owner_and_name("https://gitlab.com/a/b") is None and github_ref.owner_and_name(None) is None
    assert preflight.ago(7200) == "2 hours ago" and preflight.ago(30) == "just now"
