"""python -m coordinator.setup_check: what the dashboard token can see, said plainly."""
import pytest
from conftest import DASH, WORKER

from coordinator import setup_check
from coordinator.checkup import Status


def checks(client, run_id=None):
    client.headers.update(DASH)
    try:
        return {c.name: c for c in setup_check.gather(client, run_id)}
    finally:
        client.headers.pop("Authorization")


def pc(client, node="desktop-pc", on=True, roles=("developer",)):
    client.post("/nodes/register", json={"node_id": node, "roles": list(roles)}, headers=WORKER)
    if on:
        client.post(f"/nodes/{node}/compute", json={"enabled": True}, headers=DASH)
    client.patch(f"/nodes/{node}/roles", json={"roles": list(roles)}, headers=DASH)


def run(client, **extra):
    reply = client.post("/runs", json={"topic": "Add a palindrome check", **extra}, headers=DASH)
    assert reply.status_code == 201, reply.text
    return reply.json()["run_id"]


def test_an_empty_setup_cannot_do_any_work(client):
    found = checks(client)
    assert found["Coordinator"].status == Status.PASS
    assert found["PCs"].status == Status.WARN and found["Cloud models"].status == Status.SKIP
    assert found["Workers"].status == Status.FAIL


def test_a_ready_pc_and_a_runnable_run(client):
    pc(client)
    run_id = run(client)
    found = checks(client, run_id)
    assert found["PC desktop-pc"].status == Status.PASS and "developer" in found["PC desktop-pc"].message
    assert "Workers" not in found
    assert found["Run"].status == Status.PASS and found["Queued developer"].status == Status.PASS


def test_a_pc_that_is_off_or_lacks_the_role_is_named(client):
    pc(client, on=False)
    run_id = run(client)
    found = checks(client, run_id)
    assert found["PC desktop-pc"].status == Status.WARN and "OFF" in found["PC desktop-pc"].message
    assert found["Queued developer"].status == Status.FAIL
    assert "no PC that is online and ON has the developer role" in found["Queued developer"].message

    pc(client, roles=("tester",))
    assert checks(client, run_id)["Queued developer"].status == Status.FAIL


def test_open_items_and_a_blocked_run(client, app):
    pc(client)
    run_id = run(client)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET stage = 'BLOCKED' WHERE run_id = ?", (run_id,))
    found = checks(client, run_id)
    assert found["Run"].status == Status.FAIL and "Unblock" in found["Run"].fix
    assert checks(client, "nope")["Run"].status == Status.FAIL


def test_an_enabled_provider_without_a_key_fails(client, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    pid = client.post("/providers", json={"label": "g", "kind": "groq",
                                          "default_model": "llama-3.1-8b"}, headers=DASH).json()["provider_id"]
    found = checks(client)
    assert found["Cloud g"].status == Status.FAIL and "no API key" in found["Cloud g"].message
    assert "Workers" not in found  # A cloud model counts as something that can work.
    try:
        client.put(f"/providers/{pid}/config", json={"api_key": "sk-secret-xyz"}, headers=DASH)
        again = checks(client)
        assert again["Cloud g"].status == Status.PASS
        assert all("sk-secret" not in c.message for c in again.values())
    finally:
        client.delete(f"/providers/{pid}/credentials", headers=DASH)


def test_a_wrong_token_is_reported(client):
    client.headers.update({"Authorization": "Bearer wrong"})
    try:
        found = {c.name: c for c in setup_check.gather(client)}
    finally:
        client.headers.pop("Authorization")
    assert found["Coordinator"].status == Status.FAIL and "refused" in found["Coordinator"].message


@pytest.mark.parametrize("trigger, words", [("retries_exhausted", "used up its retries")])
def test_needs_you_items_are_explained(client, app, trigger, words):
    from coordinator import actions
    from coordinator.loop_schema import Trigger
    run_id = run(client)
    with app.state.db.transaction() as conn:
        actions.open_item(conn, Trigger(trigger), run_id, "t1", "x")
    found = checks(client)
    assert found["Needs you"].status == Status.WARN and words in found["Needs you"].message


def test_main_needs_a_token(monkeypatch, capsys):
    monkeypatch.delenv("DASHBOARD_AUTH_TOKEN", raising=False)
    assert setup_check.main([]) == 2 and "DASHBOARD_AUTH_TOKEN" in capsys.readouterr().err
