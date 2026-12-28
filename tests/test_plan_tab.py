"""The Plan tab: what it shows and sends (node), and what schema v17 stores for it."""
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from test_cloud_routing import env, get, provider  # noqa: F401 (env is a fixture)
from test_schematic_local import PC, claim, pc_on
from test_schematics import PLAN, call, generate, last, plan_step, planner, ready, session

from coordinator import db, migrate

ROOT = Path(__file__).resolve().parents[1]


def js(name, expression):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    code = f"const M = require({json.dumps(str(ROOT / 'dashboard' / name))});" \
           f"console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-"], input=code, capture_output=True, text=True,  # Windows limits a command line.
                                     encoding="utf-8", check=True, timeout=30).stdout)


# --- storage ------------------------------------------------------------------

def test_a_version_names_the_reply_that_wrote_it(env):
    app, client, cloud = env
    ready(client)
    sid = session(client)
    cloud.script = [json.dumps({**PLAN, "summary": "By the model"}), "fine"]
    generate(client, sid, "draft"), plan_step(app)
    reply, found = last(client, sid), get(client, f"/schematics/{sid}")
    assert reply["draft_version"] == 2 and found["draft"]["message_id"] == reply["message_id"]
    old = get(client, f"/schematics/{sid}/drafts/1")
    assert (old["author"], old["message_id"], old["draft"]["summary"]) == ("operator", None, "Add CSV")
    call(client, "GET", f"/schematics/{sid}/drafts/9", None, 404)
    # The plan is in the prompt once, as the draft, not again as chat.
    generate(client, sid), plan_step(app)
    assert cloud.prompt(1).count("By the model") == 1 and "(wrote plan version 2)" in cloud.prompt(1)
    assert last(client, sid)["draft_version"] is None


def test_dropped_chat_is_reported_for_the_model_that_answered(env):
    app, client, _ = env
    pc_on(client)
    pid = provider(client)
    planner(client, {"provider_id": pid})  # The cloud has room for all of it.
    other = session(client)
    call(client, "POST", f"/schematics/{other}/messages", {"content": "a" * 6000}, 201)
    generate(client, other), plan_step(app)
    assert last(client, other)["dropped_chars"] == 0
    planner(client, PC, {"provider_id": pid})
    sid = session(client)
    for text in ("a" * 6000, "b" * 6000):
        call(client, "POST", f"/schematics/{sid}/messages", {"content": text}, 201)
    generate(client, sid), plan_step(app)
    assert claim(client)["task"] is not None and last(client, sid)["dropped_chars"] > 4000


def test_v16_database_upgrades_and_keeps_its_drafts(tmp_path):
    path = tmp_path / "old.db"
    db.Database(path)
    raw = sqlite3.connect(path)
    for table in ("schematic_drafts", "schematic_messages"):
        raw.execute(f"DROP TABLE {table}")
    lines = migrate.SCHEMATICS_PATH.read_text(encoding="utf-8").splitlines()
    old = "\n".join(line.replace("DEFAULT '[]',", "DEFAULT '[]'") for line in lines
                    if not line.strip().startswith((
                        "message_id INTEGER REFERENCES", "dropped_chars", "model_options", "suggestions ")))
    raw.executescript(old)  # As v16 made them, with a comment after the last column.
    assert "dropped_chars" not in str(raw.execute("PRAGMA table_info(schematic_messages)").fetchall())
    raw.execute("INSERT INTO schematic_sessions (session_id, title, created_at, updated_at) VALUES ('s', 't', 1, 1)")
    raw.execute("INSERT INTO schematic_messages (session_id, role, content, created_at) VALUES ('s', 'user', 'hi', 1)")
    raw.execute("INSERT INTO schematic_drafts VALUES ('s', 1, '{}', 'planner', 1)")
    raw.execute("PRAGMA user_version = 16")
    raw.commit(), raw.close()
    for _ in range(2):
        store = db.Database(path)
    with store.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION
        assert conn.execute("SELECT document, message_id FROM schematic_drafts").fetchone()[:] == ("{}", None)
        assert conn.execute("SELECT content, dropped_chars FROM schematic_messages").fetchone()[:] == ("hi", None)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError), store.transaction() as conn:
        conn.execute("UPDATE schematic_drafts SET message_id = 1")  # Still append-only.


# --- what the page shows ------------------------------------------------------

def test_the_page_says_who_may_read_the_chat():
    shut = {"name": "api", "allow_cloud_review": False, "allow_cloud": False}
    agreed, open_ = {**shut, "allow_cloud": True}, {**shut, "name": "web", "allow_cloud_review": True}
    say = js("plan-sources.js", f"{json.dumps([[], [open_, shut], [agreed], [agreed, open_]])}.map(M.privacy)")
    assert "cloud ones included" in say[0] and "stays on your PC because of api." in say[1]
    assert say[2] == say[3] == "Cloud models in your planning list may read this chat."


def test_a_reply_shows_its_source_and_what_was_skipped():
    base = {"role": "assistant", "mode": "chat", "status": "done", "content": "<b>x</b>", "fallbacks": []}
    turns = [{**base, "provider_id": "ollama", "model": "qwen3:8b", "output_tokens": 12, "dropped_chars": 4100,
              "fallbacks": [{"provider_id": "g", "model": None, "reason": "HTTP 429"}]},
             {**base, "mode": "draft", "draft_version": 3}, {**base, "mode": "critique", "status": "pending", "content": ""},
             {**base, "mode": "draft", "status": "failed", "reason": "not a JSON plan"}]
    a, b, c, d = js("plan-chat.js", f"{json.dumps(turns)}.map((m) => M.turn(m, {{g: 'Groq'}}))")
    assert a["text"] == "<b>x</b>" and a["notes"] == [
        "Answered by your PC, qwen3:8b, 12 tokens",
        "The oldest 4,100 characters of the chat did not fit and were left out.", "Skipped Groq: HTTP 429"]
    assert b["text"] == "Wrote version 3 of the plan." and b["folded"] and b["notes"] == []
    assert (c["who"], c["text"]) == ("Critic", "Looking for problems in the plan...")
    assert d["text"] == "No answer: not a JSON plan" and d["folded"]  # What it said can still be read.


def test_retry_asks_for_what_is_missing():
    user, done = {"role": "user", "status": "done"}, {"role": "assistant", "status": "done", "mode": "chat"}
    cases = [[], [user], [user, done], [{**done, "status": "failed", "mode": "draft"}], [{**done, "status": "pending"}]]
    assert js("plan-chat.js", f"{json.dumps(cases)}.map(M.unanswered)") == [None, "chat", None, "draft", None]


def test_errors_become_one_line(env):
    _, client, _ = env
    sid = session(client, plan=None)
    bad = {"base_version": 0, "draft": {"parts": [{"id": "a", "goal": "g", "files": ["../x"]}]}}
    refused = json.dumps(call(client, "PUT", f"/schematics/{sid}/draft", bad, 422))
    texts = ["422: " + refused, '409: {"detail": "a reply is still being generated"}', "Failed to fetch"]
    one, two, three = js("plan-chat.js", f"{json.dumps(texts)}.map((t) => M.problem(new Error(t)))")
    assert one.startswith("parts 0 files 0: ") and "{" not in one
    assert (two, three) == ("a reply is still being generated", "Failed to fetch")


# --- what it sends ------------------------------------------------------------

def test_a_plan_written_by_hand_is_accepted(env):
    _, client, _ = env
    draft = js("plan-draft.js", """(() => { const d = M.blank();
        for (let i = 0; i < 3; i++) { d.parts.push(M.newPart(d.parts)); d.parts[i].goal = "g"; }
        d.parts[1].depends_on = M.ids("part-1, part-3"); d.parts[0].files = M.lines(" a.py \\n\\nb.py");
        M.rename(d.parts, "part-1", "api"); d.parts[0].id = "api";
        d.parts.splice(2, 1); M.rename(d.parts, "part-3", null);
        return d; })()""")
    assert draft["parts"][1]["depends_on"] == ["api"] and draft["parts"][0]["files"] == ["a.py", "b.py"]
    sid = session(client, plan=None)
    saved = call(client, "PUT", f"/schematics/{sid}/draft", {"base_version": 0, "draft": draft}, 200)
    again = {"base_version": 1, "draft": saved["draft"]}  # The page sends back what it was given.
    call(client, "PUT", f"/schematics/{sid}/draft", again, 200)
    assert js("plan-draft.js", "[[true, 1], [false, 1], [true, 2]].map(([dirty, base]) => M.outdated({dirty, base}, 2))") \
        == [True, False, False]


def test_model_lists_are_saved_and_cleared(env):
    _, client, _ = env
    pid = provider(client)
    lists = {"planner": [{"provider_id": "ollama", "model": ""}, {"provider_id": pid, "model": "m"}], "critic": []}
    body = js("model-lists.js", f"M.request({json.dumps(lists)})")
    saved = call(client, "PATCH", "/config", body, 200)["settings"]["role_models"]
    assert [c["provider_id"] for c in saved["planner"]] == ["ollama", pid] and "critic" not in saved
    cloudy = js("model-lists.js", "M.request({planner: [{provider_id: 'ollama', model: 'x-cloud'}], critic: []})")
    assert "not on the PC" in call(client, "PATCH", "/config", cloudy, 422)["detail"]
