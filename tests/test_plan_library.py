"""Plans as a list: versions, rename, copy, archive and restore, and editing parts (schema v24)."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from repo_helpers import register
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_plan_tab import js
from test_schematics import PLAN, call, counts, planner, session

from coordinator import db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))


def do(client, sid, verb, body=None, code=200):
    return call(client, "POST", f"/schematics/{sid}/{verb}", body, code)


def save(client, sid, base, plan):
    return call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": base, "draft": plan}, 200)


def frozen(client, **extra):
    sid = session(client, **extra)
    do(client, sid, "freeze", {"version": 1})
    return sid


def handed(client):
    sid = frozen(client)
    return sid, do(client, sid, "hand-off", {}, 201)["run_id"]


def forget_where(app):  # As if it was archived before version 24.
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE schematic_sessions SET archived_from = NULL")


@pytest.mark.parametrize("old", [False, True])
def test_restore_goes_back_to_where_it_was(env, old):
    app, client, _ = env
    first, (second, run_id) = frozen(client), handed(client)
    plans = {session(client): "open", first: "frozen", second: "handed_off"}
    run = get(client, f"/runs/{run_id}")
    for sid in plans:
        assert do(client, sid, "archive")["status"] == "archived"
        do(client, sid, "archive")  # Twice changes nothing.
    if old:
        forget_where(app)
    for sid, status in plans.items():
        before = get(client, f"/schematics/{sid}")
        after = do(client, sid, "restore")
        assert after["status"] == status
        assert {k: before[k] for k in ("frozen_version", "run_id", "title")} == {
            k: after[k] for k in ("frozen_version", "run_id", "title")}
        do(client, sid, "restore", code=409)
    assert get(client, f"/runs/{run_id}") == run


def test_an_old_run_number_does_not_make_a_plan_handed_off(env):
    """Rejected, reopened, frozen again, archived: the plan still names the rejected run."""
    app, client, _ = env
    for extra in ({}, {"repo_id": register(client)}):
        sid = frozen(client, plan={"parts": [{"id": "a", "goal": "g", "checks": ["pytest"]}]}, **extra)
        run_id = do(client, sid, "hand-off", {}, 201)["run_id"]
        call(client, "POST", f"/runs/{run_id}/loop-schema/reject", {}, 200)
        do(client, sid, "reopen")
        do(client, sid, "archive")
        forget_where(app)
        assert do(client, sid, "restore")["status"] == "open"
        do(client, sid, "freeze", {"version": 1})
        do(client, sid, "archive")
        forget_where(app)
        assert do(client, sid, "restore")["status"] == "frozen"
        do(client, sid, "hand-off", {}, 201)
        do(client, sid, "archive")
        forget_where(app)
        assert do(client, sid, "restore")["status"] == "handed_off"


def test_archived_plans_never_push_out_an_active_one(env):
    _, client, _ = env
    active = session(client)
    for _ in range(51):
        do(client, session(client, plan=None), "archive")
    assert active not in [p["session_id"] for p in get(client, "/schematics")]
    assert [p["session_id"] for p in get(client, "/schematics?archived=false")] == [active]
    assert len(get(client, "/schematics?archived=true&limit=200")) == 51


def test_rename_only_while_editing(env):
    _, client, _ = env
    sid = session(client)
    assert call(client, "PATCH", f"/schematics/{sid}", {"title": " New name "}, 200)["title"] == "New name"
    for bad in ({"title": " "}, {"title": "x", "status": "open"}, {}):
        call(client, "PATCH", f"/schematics/{sid}", bad, 422)
    do(client, sid, "freeze", {"version": 1})
    assert "being edited" in call(client, "PATCH", f"/schematics/{sid}", {"title": "Other"}, 409)["detail"]


def test_a_copy_has_the_plan_but_not_the_chat_or_the_permission(env):
    app, client, _ = env
    planner(client, {"provider_id": provider(client), "model": "m"})
    sid = session(client, plan=None, repo_id=register(client, url="https://github.com/o/n"), allow_cloud=True)
    call(client, "PATCH", f"/schematics/{sid}/sources/{get(client, f'/schematics/{sid}')['repo_id']}", {"base_ref": "dev"})
    save(client, sid, 0, PLAN)
    save(client, sid, 1, {**PLAN, "summary": "Newest"})
    do(client, sid, "messages", {"content": "secret talk"}, 201)
    do(client, sid, "archive")  # Also works from the archive.
    before = counts(app)
    made = do(client, sid, "copy", code=201)
    assert (made["title"], made["status"], made["latest_version"], made["run_id"]) == ("Copy of CSV export", "open", 1, None)
    new = get(client, f"/schematics/{made['session_id']}")
    assert new["draft"]["draft"]["summary"] == "Newest" and new["messages"] == []
    [source] = new["sources"]
    assert (source["allow_cloud"], source["base_ref"], source["run_id"]) == (False, "dev", None)
    assert do(client, made["session_id"], "copy", code=201)["title"] == "Copy of CSV export"
    assert counts(app)["tasks"] == before["tasks"] if isinstance(before, dict) else counts(app) == before
    empty = do(client, session(client, plan=None), "copy", code=201)
    assert empty["latest_version"] == 0


def test_versions_are_listed_and_brought_back_as_new_ones(env):
    _, client, _ = env
    sid = session(client)
    save(client, sid, 1, {**PLAN, "summary": "x" * 900})
    listed = get(client, f"/schematics/{sid}/drafts")
    assert [(v["version"], v["author"], v["parts"], len(v["summary"])) for v in listed] == [
        (2, "operator", 2, 200), (1, "operator", 2, 7)]
    old = get(client, f"/schematics/{sid}/drafts/1")["draft"]
    assert save(client, sid, 2, old)["version"] == 3
    assert get(client, f"/schematics/{sid}/drafts/1")["draft"] == old
    assert client.get("/schematics/nope/drafts", headers=DASH).status_code == 404
    assert client.get(f"/schematics/{sid}/drafts", headers=WORKER).status_code == 403


def test_no_passkey_but_never_with_cloud_permission():
    from signin import needs_passkey
    for method, path in (("POST", "/schematics/x/restore"), ("POST", "/schematics/x/copy"), ("PATCH", "/schematics/x")):
        assert not needs_passkey(method, path, {}) and needs_passkey(method, path, {"allow_cloud": True})


def test_v23_database_keeps_its_plans(tmp_path):
    path = tmp_path / "old.db"
    db.Database(path)
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE schematic_sessions DROP COLUMN archived_from")
    raw.execute("INSERT INTO schematic_sessions (session_id, title, status, created_at, updated_at) VALUES ('s', 't', 'archived', 1, 2)")
    raw.execute("INSERT INTO schematic_drafts (session_id, version, document, author, created_at) VALUES ('s', 1, '{}', 'operator', 1)")
    before = [raw.execute(f"SELECT * FROM {t}").fetchall() for t in ("schematic_sessions", "schematic_drafts")]
    raw.execute("PRAGMA user_version = 23")
    raw.commit(), raw.close()
    for _ in range(2):
        store = db.Database(path)
    with store.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 25
        after = [[tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in ("schematic_sessions", "schematic_drafts")]
    assert after == [[(*before[0][0], None)], before[1]]


# --- the page -----------------------------------------------------------------

def test_a_duplicate_can_be_frozen_in_a_repo(env):
    _, client, _ = env
    plan = {"summary": "", "open_questions": [], "parts": [
        {"id": "api", "goal": "g", "files": ["a.py"], "invariants": [], "risks": [], "checks": [],
         "depends_on": [], "roles": ["developer"], "role_models": {}}]}
    code = f"((p) => {{ M.duplicate(p, p.parts[0], REPO); M.duplicate(p, p.parts[0], REPO); return p; }})({json.dumps(plan)})"
    chain = js("plan-parts.js", code.replace("REPO", "true"))
    assert [(p["id"], p["depends_on"]) for p in chain["parts"]] == [("api", []), ("api-3", ["api"]), ("api-2", ["api"])]
    one = js("plan-parts.js", code.replace("REPO", "true").replace("M.duplicate(p, p.parts[0], true); return", "return", 1))
    sid = session(client, plan=one, repo_id=register(client))
    do(client, sid, "freeze", {"version": 1})
    free = js("plan-parts.js", code.replace("REPO", "false"))
    assert all(p["depends_on"] == [] for p in free["parts"])
    do(client, session(client, plan=free), "freeze", {"version": 1})


def test_undo_puts_back_the_part_and_what_waited_for_it():
    out = js("plan-parts.js", r"""(() => {
      const part = (id, depends_on = []) => ({ id, goal: id, depends_on });
      const show = (p) => p.parts.map((x) => x.id + ":" + x.depends_on.join("+")).join(" ");
      const plan = { parts: [part("a"), part("b", ["a"]), part("c", ["b"])] }, gone = [], out = [];
      M.remove(plan, gone, plan.parts[1]); out.push(show(plan));
      M.remove(plan, gone, plan.parts[0]); out.push(show(plan));
      plan.parts[0].goal = "changed later";
      M.undo(plan, gone, true); out.push(show(plan));
      M.rename(M.everyone(plan, gone), "a", "x"); plan.parts[0].id = "x";
      M.undo(plan, gone, true); out.push(show(plan), plan.parts[2].goal, M.undo(plan, gone, true));
      // The name was taken meanwhile, and in a repo c already waits for another part.
      M.remove(plan, gone, plan.parts[1]); plan.parts.push(part("b")); plan.parts[1].depends_on = ["x"];
      M.undo(plan, gone, true); out.push(show(plan));
      M.move(plan, plan.parts[0], 1); M.move(plan, plan.parts[0], -1); out.push(plan.parts.map((p) => p.id).join());
      return out; })()""")
    assert out == ["a: c:", "c:", "a: c:", "x: b:x c:b", "changed later", None, "x: b-2:x c:x b:", "b-2,x,c,b"]


def test_names_stay_valid():
    long = "a" * 40
    assert js("plan-parts.js", f"[M.freeId([{{id: '{long}'}}], '{long}'), M.freeId([{{id: ''}}], ''), M.freeId([], 'x-2')]") == [
        "a" * 38 + "-2", "part-2", "x-2"]


def test_kept_edits_need_the_right_form():
    good = {"base": 2, "plan": {"summary": "s", "open_questions": [], "parts": [
        {"id": "a", "goal": "", "files": [], "invariants": [], "risks": [], "checks": [], "depends_on": [], "roles": ["developer"]}]}}
    bad = [None, "", "{}", json.dumps({**good, "base": "2"}), json.dumps({"base": 1, "plan": {**good["plan"], "parts": [{"id": "a"}]}})]
    found = js("plan-keep.js", f"[M.unpack(M.pack({json.dumps(good)})), ...{json.dumps(bad)}.map(M.unpack)]")
    assert found == [{**good, "dirty": True, "removed": []}] + [None] * 5
