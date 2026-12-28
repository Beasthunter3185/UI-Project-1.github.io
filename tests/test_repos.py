"""Repo registry, run validation, the v13 upgrade, and the coordinator's side of the gate."""
import sqlite3

import pytest
from conftest import DASH, WORKER
from repo_helpers import PYTEST, detail, enable, register, repo_run

from coordinator import db, migrate

SHA, HEAD = "a" * 40, "b" * 40


@pytest.mark.parametrize("path", ["C:/x", "C:\\x", "/etc", "../x", "a/b", "a\\b", "..", ".", ".git",
                                  "", "nul", "con.txt", "x.", "\\\\srv\\share", "~", "a\nb"])
def test_root_path_is_one_folder_name(client, path):
    reply = client.post("/repos", json={"name": "x", "root_path": path}, headers=DASH)
    assert reply.status_code == 422, path


@pytest.mark.parametrize("url", ["http://github.com/a/b", "https://evil.example/a/b", "file:///c:/x",
                                 "https://github.com.evil.example/a/b", "https://u:p@github.com/a/b",
                                 "https://github.com/a/ghp_0123456789abcdef0123", "git@github.com:a/b"])
def test_url_allowlist(client, url):
    body = {"name": "x", "root_path": "x", "url": url}
    assert client.post("/repos", json=body, headers=DASH).status_code == 422


def test_registry_crud_and_tokens(client):
    repo = register(client, url="https://github.com/a/b")
    assert client.post("/repos", json={"name": "other", "root_path": "DEMO"}, headers=DASH).status_code == 409
    assert client.get("/repos", headers=WORKER).status_code == 403
    assert client.post("/repos", json={"name": "y", "root_path": "y"}, headers=WORKER).status_code == 403
    assert client.get("/repos", headers=DASH).json()[0]["allow_cloud_review"] is False
    repo_run(client, repo)
    assert client.delete(f"/repos/{repo}", headers=DASH).status_code == 409  # In use.
    spare = register(client, "spare")
    assert client.delete(f"/repos/{spare}", headers=DASH).status_code == 204
    assert client.delete(f"/repos/{spare}", headers=DASH).status_code == 404


def test_run_validation(client):
    repo = register(client)

    def post(**body):
        return client.post("/runs", json={"topic": "t", **body}, headers=DASH).status_code

    assert post(max_rounds=2) == 422 and post(stop_hook_policy=PYTEST) == 422  # Need a repo.
    assert post(repo_id=repo) == 422  # Needs a policy.
    assert post(repo_id="nope", stop_hook_policy=PYTEST) == 404
    for checks in ([], [{"name": "rm -rf"}], [{"name": "pytest", "command": "x"}],
                   [{"name": "pytest"}, {"name": "pytest"}], [{"name": "pytest", "required": False}]):
        assert post(repo_id=repo, stop_hook_policy={"checks": checks}) == 422, checks
    assert client.get("/runs", headers=DASH).json() == []


def test_cloud_is_refused_for_work_and_opt_in_for_reviews(client, app):
    from test_cloud_routing import provider
    from coordinator import runtime_keys
    pid = client.post("/providers", json={"label": "g", "kind": "groq", "default_model": "m"},
                      headers=DASH).json()["provider_id"]
    client.put(f"/providers/{pid}/config", json={"api_key": "k" * 20}, headers=DASH)
    assert provider and runtime_keys.any_keys()
    repo = register(client)
    body = {"topic": "t", "repo_id": repo, "stop_hook_policy": PYTEST}

    def post(**extra):
        return client.post("/runs", json={**body, **extra}, headers=DASH).status_code

    reviewer = {"role_routing": {"tester": {"provider_id": pid}}}
    assert post(provider_id=pid) == 422
    assert post(role_routing={"developer": {"provider_id": pid}}) == 422
    assert post(**reviewer) == 422
    assert client.patch(f"/repos/{repo}", json={"allow_cloud_review": True}, headers=DASH).status_code == 200
    assert post(**reviewer) == 201 and post(role_routing={"developer": {"provider_id": pid}}) == 422
    # Not through the back door either: a task added to the run by hand.
    run_id = repo_run(client, repo, auto_fan_out=False)
    task = {"topic": "t", "run_id": run_id, "payload": {"prompt": "p"}, "provider_id": pid}
    assert client.post("/tasks", json=task, headers=DASH).status_code == 422


def claim(client, node="pc", repos=("demo",)):
    body = {"node_id": node, **({"repos": list(repos)} if repos else {})}
    return client.post("/tasks/claim", json=body, headers=WORKER).json()


class Held:
    """A leased repo task, driven by hand over HTTP."""

    def __init__(self, client, got):
        self.client, self.task = client, got["task"]
        self.proof = {"node_id": got["lease"]["node_id"], "lease_id": got["lease"]["lease_id"]}

    def post(self, path, **body):
        return self.client.post(f"/tasks/{self.task['task_id']}/{path}", json={**self.proof, **body}, headers=WORKER)

    def base(self, sha=SHA, **changes):
        t = self.task
        return self.post("progress", report={
            "run_id": t["run_id"], "sub_loop_id": t["payload"].get("sub_loop_id", "main"),
            "attempt": t["attempt"], "branch": t["work_branch"], "base_sha": sha, **changes})

    def to(self, *stages):
        return [self.post("advance", to_stage=s).status_code for s in stages]

    def gate(self, status="passed", code=0, head=HEAD, name="pytest", **more):
        return self.post("gate", head_sha=head, results=[
            {"name": name, "status": status, "exit_code": code, "duration_seconds": 1, **more}])


def held(client, **run):
    enable(client)
    run_id = repo_run(client, register(client), **run)
    return run_id, Held(client, claim(client))


def test_only_a_worker_with_the_repo_gets_the_task_and_the_run_stays_there(client):
    enable(client), enable(client, "pc2")
    run_id = repo_run(client, register(client), auto_fan_out=False)
    for sub in ("a", "b"):
        body = {"topic": "t", "run_id": run_id, "payload": {"prompt": "p", "sub_loop_id": sub}}
        assert client.post("/tasks", json=body, headers=DASH).status_code == 201
    assert client.post("/tasks", json=body, headers=DASH).status_code == 409  # b has a worker already.
    for repos in ((), ("other",), ("DEMO",)):  # The first is an older worker.
        assert claim(client, repos=repos)["task"] is None
    first = claim(client)
    assert first["repo"]["root_path"] == "demo" and first["repo"]["base_ref"] == "main"
    task = first["task"]
    assert task["work_branch"] == f"wip/{run_id}/a" and task["worktree_path"] == f"demo/{run_id}/a"
    assert claim(client, "pc2")["task"] is None  # The branches live on pc.
    assert claim(client)["task"]["work_branch"] == f"wip/{run_id}/b"
    assert detail(client, run_id)["repo_node_id"] == "pc"


def test_nothing_passes_without_a_gate(client):
    _, h = held(client)
    assert h.to("ISOLATE", "RUN", "GOVERN") == [200] * 3
    for verdict in ("PASS", "WARN"):
        assert h.post("verdict", verdict=verdict).status_code == 409
    assert h.to("TRACE") == [409]
    assert h.gate().status_code == 409  # No base commit reported yet.
    assert h.base(branch="wip/" + "c" * 12 + "/main").status_code in (409, 422)
    assert h.base("abc1234").status_code == 409  # Must be the full id.
    assert h.base().status_code == 200 and h.base(HEAD).status_code == 409  # Fixed.
    assert h.gate(head=SHA).status_code == 409  # No change.
    assert h.gate(name="ruff").status_code == 409  # Not the policy's checks.
    assert h.gate("passed", 1).status_code == 422
    assert h.gate(output="x" * 4001).status_code == 422
    wrong = {**h.proof, "lease_id": "0" * 32}
    body = {**wrong, "head_sha": HEAD, "results": [{"name": "pytest", "status": "passed", "exit_code": 0, "duration_seconds": 1}]}
    assert client.post(f"/tasks/{h.task['task_id']}/gate", json=body, headers=WORKER).status_code == 409
    assert client.post(f"/tasks/{h.task['task_id']}/gate", json=body, headers=DASH).status_code == 403
    assert h.gate().json() == {"passed": True, "attempt": 1}
    assert h.gate().status_code == 409  # One set of results per attempt.
    assert h.post("verdict", verdict="PASS").status_code == 200 and h.to("TRACE", "REACH") == [200, 200]


@pytest.mark.parametrize("status,code", [("failed", 1), ("timeout", None), ("error", None)])
def test_a_failed_gate_costs_one_round_and_explains_itself(client, status, code):
    run_id, h = held(client, max_retries=5, max_rounds=2)
    h.to("ISOLATE", "RUN", "GOVERN"), h.base()
    reply = h.gate(status, code, output="E assert 1 == 2\nBearer abcdefghijklmnop1234567890")
    assert reply.json()["passed"] is False
    assert h.to("TRACE") == [409]  # The lease went with the attempt.
    again = claim(client)
    assert again["task"]["attempt"] == 2 and again["repo"]["base_sha"] == SHA
    critique = again["task"]["payload"]["critique"]
    assert "assert 1 == 2" in critique and status in critique and "abcdefghijklmnop" not in critique
    # A pass from attempt 1 would not count here, and max_rounds beats the larger max_retries.
    h = Held(client, again)
    h.to("ISOLATE", "RUN", "GOVERN"), h.base()
    assert h.to("TRACE") == [409]
    h.gate(status, code)
    run = detail(client, run_id)
    assert run["stage"] == "BLOCKED" and claim(client)["task"] is None
    assert client.post(f"/runs/{run_id}/unblock", headers=DASH).status_code == 422
    assert client.post(f"/runs/{run_id}/unblock", json={}, headers=DASH).status_code == 200
    assert claim(client)["task"]["attempt"] == 3


def test_results_are_append_only_and_usage_still_needs_the_lease(client, app):
    _, h = held(client)
    usage = {"input_tokens": 1, "output_tokens": 2, "duration_seconds": None, "duration_source": None}
    assert h.post("usage", **usage).status_code == 204
    h.to("ISOLATE", "RUN", "GOVERN"), h.base(), h.gate("failed", 1)
    assert h.post("usage", **usage).status_code == 409
    assert client.get("/nodes", headers=DASH).json()[0]["tokens_per_sec"] is None
    for sql in ("UPDATE gate_results SET status = 'passed'", "DELETE FROM gate_results"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"), app.state.db.transaction() as conn:
            conn.execute(sql)


def test_two_dependencies_are_merged_and_the_name_combined_is_taken(client):
    run_id = repo_run(client, register(client), auto_fan_out=False)
    subs = [{"sub_loop_id": s, "goal": s, "depends_on": d} for s, d in (("a", []), ("b", []), ("c", ["a", "b"]))]
    schema = {"run_id": run_id, "sub_loops": subs, "requires_approval": True}
    taken = {**schema, "sub_loops": [{"sub_loop_id": "combined", "goal": "g"}]}
    assert client.post(f"/runs/{run_id}/loop-schema", json=taken, headers=DASH).status_code == 409
    assert client.post(f"/runs/{run_id}/loop-schema", json=schema, headers=DASH).status_code == 201


def test_v12_database_upgrades_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old.db"
    db.init_db(path)
    raw = sqlite3.connect(path)
    # Back to v12: drop what v13 added.
    for table in ("gate_results", "repos"):
        raw.execute(f"DROP TABLE {table}")
    for table, columns in {"runs": ("repo_id", "base_ref", "max_rounds", "stop_hook_policy", "repo_node_id"),
                           "tasks": ("repo_id", "worktree_path", "work_branch", "base_sha")}.items():
        text = raw.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        kept = [r[1] for r in raw.execute(f"PRAGMA table_info({table})") if r[1] not in columns]
        assert text and len(kept) > 10
        raw.execute(f"CREATE TABLE {table}_x AS SELECT {', '.join(kept)} FROM {table}")
        raw.execute(f"DROP TABLE {table}")
        raw.execute(f"ALTER TABLE {table}_x RENAME TO {table}")
        raw.execute(f"CREATE UNIQUE INDEX {table}_key ON {table} ({table[:-1]}_id)")  # As the real key.
    raw.execute("INSERT INTO runs (run_id, topic, topic_slug, stage, status, max_retries, spec, run_dir, created_at, updated_at, backend) "
                "VALUES ('r1', 't', 't', 'RUN', 'running', 2, '{}', 'd', 1, 1, 'ollama')")
    raw.execute("INSERT INTO tasks (task_id, topic, payload, stage, status, created_at, run_id, attempt, failures, backend, outages) "
                "VALUES ('t1', 't', '{}', 'FAN_OUT', 'queued', 1, 'r1', 0, 0, 'ollama', 0)")
    raw.execute("PRAGMA user_version = 12")
    raw.commit(), raw.close()
    for _ in range(2):  # Safe to repeat.
        store = db.Database(path)
    with store.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 28
        run, task = db.run_row(conn, "r1"), db.task_row(conn, "t1")
        assert run["topic"] == "t" and run["repo_id"] is None and task["base_sha"] is None
        assert conn.execute("SELECT COUNT(*) FROM repos").fetchone()[0] == 0
