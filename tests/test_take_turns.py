"""The day's allowance of cloud providers, and reviewers that take turns (step 6)."""
import time

import pytest
from conftest import DASH
from test_chain import by_role
from test_cloud_routing import KEY, env, get, provider, step  # noqa: F401
from test_hierarchy import events, pc, post

from coordinator import allowance, limits, model_check, model_check_prompts

PASS = "ok\nVERDICT: PASS"


def flush(app):
    with app.state.db.transaction() as conn:
        app.state.limits.day.flush(conn)


def drain(app):
    while step(app):
        flush(app)


def limit(client, pid, **values):
    assert client.patch(f"/providers/{pid}", json=values, headers=DASH).status_code == 200


def view(client, pid):
    return next(p for p in get(client, "/limits")["providers"] if p["provider_id"] == pid)


def three(client):
    return provider(client, label="dev"), provider(client, label="a"), provider(client, label="b")


def reviewed(client, dev, reviewers, **extra):
    return post(client, role_models={"developer": [{"provider_id": dev}],
                                     "tester": [{"provider_id": p} for p in reviewers],
                                     "contrarian": [{"provider_id": dev}]}, **extra).json()["run_id"]


def the_tester(client, run_id):
    return by_role(client, run_id, "tester")[0]


# --- the day ------------------------------------------------------------------

def test_the_day_is_counted_and_survives_a_restart(env):  # noqa: F811
    app, client, _ = env
    pid = provider(client)
    limit(client, pid, daily_requests=2)
    run_id = post(client, provider_id=pid, chain_reviews=False).json()["run_id"]
    drain(app)
    assert (view(client, pid)["day_requests"], view(client, pid)["daily_requests"]) == (1, 2)
    fresh = limits.ProviderLimits()
    with app.state.db.transaction() as conn:
        fresh.day.load(conn)
    assert fresh.day.used(pid)[0] == 1 and get(client, f"/runs/{run_id}")["status"] == "completed"
    limit(client, pid, daily_requests=0)  # Takes the limit away.
    assert view(client, pid)["daily_requests"] is None
    client.delete(f"/providers/{pid}", headers=DASH)
    app.state.limits.day.add(pid, requests=1)
    flush(app)  # Nothing to count for any more; no error.


def test_a_used_up_provider_is_skipped_before_it_refuses(env):  # noqa: F811
    app, client, cloud = env
    a, b = provider(client, label="a"), provider(client, label="b")
    limit(client, a, daily_requests=1)
    lists = {"developer": [{"provider_id": a}, {"provider_id": b}]}
    runs = [post(client, chain_reviews=False, role_models=lists).json()["run_id"] for _ in range(2)]
    alone = post(client, chain_reviews=False, provider_id=a).json()["run_id"]
    drain(app)
    assert [by_role(client, r, "developer")[0]["provider_id"] for r in runs] == [a, b]
    assert by_role(client, alone, "developer")[0]["status"] == "queued" and len(cloud.requests) == 2
    assert view(client, a)["day_opens_at"] > time.time() + 23 * 3600


def test_the_day_is_the_last_24_hours():
    day, row = allowance.Allowance(), {"provider_id": "p", "daily_requests": 3, "daily_tokens": 100}
    start = 1_000_000 * 3600.0
    day.add("p", requests=2, now=start)
    day.add("p", requests=1, now=start + 3600)
    assert day.opens_at(row, start + 3601) == start + 25 * 3600
    assert day.opens_at(row, start + 25 * 3600) is None and day.used("p", start + 25 * 3600) == (1, 0)
    day.add("p", tokens=150, now=start + 26 * 3600)
    assert day.opens_at(row, start + 26 * 3600) == start + 51 * 3600
    assert allowance.Allowance().opens_at({"provider_id": "p", "daily_requests": None, "daily_tokens": None}) is None


# --- turns --------------------------------------------------------------------

def test_reviewers_are_shared_out_by_what_is_left(env):  # noqa: F811
    app, client, _ = env
    dev, a, b = three(client)
    limit(client, a, daily_requests=2)
    limit(client, b, daily_requests=100)
    app.state.limits.day.add(a, requests=1)
    flush(app)
    first = reviewed(client, dev, [a, b], take_turns=["tester"])
    top = reviewed(client, dev, [a, b])
    step(app), step(app)
    assert the_tester(client, first)["provider_id"] == b and the_tester(client, top)["provider_id"] == a


def test_waiting_work_counts_so_two_runs_do_not_pick_the_same(env):  # noqa: F811
    app, client, _ = env
    dev, a, b = three(client)
    runs = [reviewed(client, dev, [a, b], take_turns=["tester"]) for _ in range(2)]
    step(app), step(app)
    assert {the_tester(client, r)["provider_id"] for r in runs} == {a, b}


def test_a_part_keeps_its_reviewer_over_its_attempts(env):  # noqa: F811
    app, client, cloud = env
    dev, a, b = three(client)
    run_id = reviewed(client, dev, [a, b], take_turns=["tester"], max_retries=2)
    # The first reviewer is retired, so the second takes over; it then rejects and reads again.
    cloud.script = ["v1", 404, "PROBLEMS:\n1. no\nVERDICT: FAIL", "v2", PASS, PASS]
    drain(app)
    assert get(client, f"/runs/{run_id}")["status"] == "completed"
    assert the_tester(client, run_id)["provider_id"] == b and len(events(app)) == 1
    assert by_role(client, run_id, "developer")[0]["failures"] == 1  # Only the rejection.


def test_two_busy_providers_do_not_pass_a_task_back_and_forth(env):  # noqa: F811
    app, client, cloud = env
    dev, a, b = three(client)
    run_id = reviewed(client, dev, [a, b], take_turns=["tester"])
    cloud.script = ["v1", 429, 429]
    drain(app)
    task = the_tester(client, run_id)
    assert task["status"] == "queued" and task["failures"] == 0
    assert len(events(app)) == 1 and len(cloud.requests) == 3


# --- room for the review ------------------------------------------------------

def measured(app, pid, chars, reason=""):
    with app.state.db.transaction() as conn:
        url = conn.execute("SELECT base_url FROM providers WHERE provider_id = ?", (pid,)).fetchone()[0]
        model_check.save(conn, url, model_check.ModelCheck(
            provider_id=pid, model="llama-3.1-8b", status="passed", reason=reason, seconds=1,
            max_chars=chars, checked_at=time.time()))


@pytest.mark.parametrize("turns", [[], ["tester"]])
def test_a_long_review_goes_to_a_model_with_room(env, turns):  # noqa: F811
    app, client, cloud = env
    dev, a, b = three(client)
    measured(app, a, 1000)
    measured(app, b, 25_000)
    run_id = reviewed(client, dev, [a, b], take_turns=turns)
    cloud.script = ["x" * 5000, PASS, PASS]
    drain(app)
    assert the_tester(client, run_id)["provider_id"] == b and len(cloud.requests) == 3
    assert "more than this model could read" in events(app)[0]["reason"]


def test_without_a_model_with_room_it_is_sent_whole_and_the_story_says_so(env):  # noqa: F811
    app, client, cloud = env
    dev, a, b = three(client)
    measured(app, a, 1000)
    measured(app, b, 1000)
    run_id = reviewed(client, dev, [a, b])
    cloud.script = ["x" * 5000, PASS, PASS]
    drain(app)
    assert "x" * 5000 in cloud.prompt(1) and not events(app)
    steps = [s["what"] for s in get(client, f"/runs/{run_id}/story")["steps"]]
    assert any("no other model has room" in s for s in steps)


def test_only_a_measured_limit_counts(env):  # noqa: F811
    app, client, _ = env
    a, b = provider(client), provider(client)
    measured(app, a, model_check_prompts.SIZES[0] + 800)  # Read everything it was given.
    measured(app, b, 1000, f"{model_check.NOT_TRIED}: busy")
    with app.state.db.transaction() as conn:
        fits = model_check.fits(conn, 10**6)
        assert fits({"provider_id": a}) and fits({"provider_id": b}) and fits({"provider_id": "ollama"})


# --- settings and approval ----------------------------------------------------

def test_the_saved_setting_is_copied_and_part_of_the_approval(env):  # noqa: F811
    app, client, _ = env
    dev, a, b = three(client)
    saved = client.patch("/config", json={"take_turns": ["tester"], "role_models": {
        "tester": [{"provider_id": a}, {"provider_id": b}]}}, headers=DASH)
    assert saved.json()["settings"]["take_turns"] == ["tester"]
    assert client.patch("/config", json={"take_turns": ["developer"]}, headers=DASH).status_code == 422
    assert post(client, spec={"take_turns": ["tester"]}).status_code == 422
    seen = []
    for extra in ({}, {"take_turns": []}):
        run_id = post(client, auto_fan_out=False, **extra).json()["run_id"]
        plan = {"run_id": run_id, "requires_approval": True, "sub_loops": [
            {"sub_loop_id": "one", "goal": "g", "roles": ["developer", "tester"]}]}
        assert client.post(f"/runs/{run_id}/loop-schema", json=plan, headers=DASH).is_success
        seen.append(get(client, f"/runs/{run_id}/loop-schema"))
        assert client.post(f"/runs/{run_id}/loop-schema/approve", json={}, headers=DASH).is_success
        assert "take_turns" not in by_role(client, run_id, "developer")[0]["payload"]
    assert [s["take_turns"] for s in seen] == [["tester"], []]


def test_a_private_repo_stays_private_with_turns(env):  # noqa: F811
    from coordinator import hierarchy, providers
    app, client, _ = env
    a = provider(client)
    pc(client)
    with app.state.db.transaction() as conn:
        repo = {"allow_cloud_review": 0, "name": "demo"}
        with pytest.raises(providers.ProviderConflict):
            hierarchy.check(conn, "tester", {"provider_id": a}, repo)
        choice = hierarchy.pick(conn, "tester", [{"provider_id": a}, {"provider_id": "ollama"}], repo, share=True)
    assert choice == {"provider_id": "ollama"}
