"""The guided Plan tab: the next step, the main button, and a reason for every button that is off."""
import itertools
import json
import re
from pathlib import Path

from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_tab import js
from test_schematics import call, session

DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"


def part(name="api", goal="g", **extra):
    return {"id": name, "goal": goal, "files": [], "invariants": [], "risks": [], "checks": [], "depends_on": [],
            "roles": ["developer"], "role_models": {}, **extra}


def plan(*parts, questions=()):
    return {"summary": "", "parts": list(parts), "open_questions": list(questions)}


BASE = {"status": "open", "handed": None, "version": 0, "dirty": False, "waiting": False, "busy": False,
        "models": True, "plan": plan(part()), "repos": 0, "accepted": False, "failed": False}


def step(**changes):
    found = js("plan-steps.js", f"M.next({json.dumps(BASE | changes)})")
    return found["step"], found["main"] and found["main"]["id"], (found["main"] or {}).get("why"), found["note"]


def test_the_main_button_for_every_state():
    empty = plan(part(goal=""))
    cases = [
        ({"plan": empty}, (0, "write", "")),
        ({"plan": empty, "models": False}, (0, "save", "Part api has no goal yet.")),
        ({"dirty": True, "models": False}, (1, "save", "")),
        ({"dirty": True, "version": 3}, (1, "save", "")),
        ({"waiting": True}, (0, None, None)), ({"waiting": True, "dirty": True, "version": 1}, (1, None, None)),
        ({"version": 1}, (1, "check", "")),
        ({"status": "frozen", "version": 1}, (2, "handoff", "")),
        ({"status": "handed_off", "handed": "pending"}, (3, "alerts", "")),
        ({"status": "handed_off", "handed": "mixed"}, (3, "alerts", "")),
        ({"status": "handed_off", "handed": "rejected"}, (3, "edit", "")),
        ({"status": "handed_off", "handed": "approved"}, (3, "run", "")),
        ({"status": "handed_off", "handed": None}, (3, "run", "")),
        ({"status": "archived"}, (None, None, None))]
    for changes, expected in cases:
        assert step(**changes)[:3] == expected, changes
    assert "did not work" in step(failed=True)[3]


def test_a_button_is_never_off_without_a_reason():
    """Every combination of facts: either a button can be pressed, or a sentence says why not."""
    keys = ("status", "handed", "version", "dirty", "waiting", "busy", "models", "plan")
    plans = [plan(), plan(part()), plan(part(goal=" "))]
    states = [dict(zip(keys, row)) for row in itertools.product(
                  ("open", "frozen", "handed_off", "archived"), (None, "pending", "rejected"), (0, 2), (True, False),
                  (True, False), (True, False), (True, False), range(len(plans)))]
    rows = json.dumps([list(s.values()) for s in states], separators=(",", ":"))  # Short: it is a command line.
    found = js("plan-steps.js", f"""((plans, base) => {rows}.map(([status, handed, version, dirty, waiting, busy, models, p]) =>
        ({{ ...base, status, handed, version, dirty, waiting, busy, models, plan: plans[p] }})).map((s) => [M.next(s), M.chat(s)])
        )({json.dumps(plans)}, {json.dumps(BASE)})""")
    for state, (now, chat) in zip(states, found):
        assert now["note"] or now["main"], state
        assert now["main"] is None or isinstance(now["main"]["why"], str) and now["main"]["text"]
        if state["busy"] or state["waiting"] or not state["models"]:
            assert all(len(chat[k]) > 5 for k in ("send", "write", "critique")), state
        if state["dirty"]:
            assert chat["write"] and chat["critique"]


def test_the_page_and_the_coordinator_agree(env):
    """What the page calls fine is saved; what it stops would have been refused."""
    _, client, _ = env
    cases = [plan(), plan(part("")), plan(part("Api")), plan(part("a"), part("a")), plan(part(goal="")),
             plan(part(depends_on=["x"])), plan(part("a", depends_on=["a"])), plan(part("a" * 41)),
             plan(part()), plan(part("a"), part("b", depends_on=["a"])), plan(part("a" * 40), part("2_b-"))]
    whys = js("plan-steps.js", f"{json.dumps(cases)}.map(M.saveProblem)")
    for case, why in zip(cases, whys):
        sid = session(client, plan=None)
        code = client.put(f"/schematics/{sid}/draft", json={"base_version": 0, "draft": case},
                          headers={"Authorization": "Bearer test-dashboard"}).status_code
        assert (code == 200) == (why == ""), (case, why, code)


def test_what_stops_a_check():
    two = plan(part("a"), part("b"), part("c", depends_on=["a", "b"]))
    asks = [(plan(part(), questions=["q"]), 0, False), (plan(part(), questions=["q"]), 0, True), (two, 0, False),
            (plan(part("combined")), 1, False), (plan(part()), 2, False), (plan(part(source="x")), 2, False)]
    whys = js("plan-steps.js", f"{json.dumps(asks)}.map((a) => M.checkProblem(...a))")
    assert ["1 open question is left" in whys[0], whys[1], whys[2]] == [True, "", ""]
    assert "Rename that part" in whys[3] and "which repo" in whys[4] and whys[5] == ""


def test_a_new_plan_starts_with_one_part_and_sensible_checks(env):
    names = ["pytest", "ruff"]
    assert js("model-lists.js", f"[M.startChecks([], ['ruff'], {names}), M.startChecks([{{}}], ['ruff'], {names}), "
              f"M.startChecks([{{}}], [], {names}), M.startChecks([{{}}], [], ['ruff'])]") == [[], ["ruff"], ["pytest"], []]
    made = js("plan-draft.js", "M.starter(['pytest'])")
    assert [(p["id"], p["goal"], p["checks"]) for p in made["parts"]] == [("part-1", "", ["pytest"])]
    _, client, _ = env
    made["parts"][0]["goal"] = "g"
    call(client, "PUT", f"/schematics/{session(client, plan=None)}/draft", {"base_version": 0, "draft": made}, 200)


def test_nothing_in_the_plan_tab_approves():
    for file in DASHBOARD.glob("plan-*.js"):
        assert not re.search(r"/approve|loop-schema/(?!$)", file.read_text(encoding="utf-8")), file.name
