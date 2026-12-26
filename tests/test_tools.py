"""Tools: installed on a PC, switched on per repo, approved with the run (worker_node/tools.py)."""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest
import repo_helpers as repos

pytest.importorskip("mcp")
import tool_server  # noqa: E402
from mcp import Client  # noqa: E402

import worker_app  # noqa: E402
from coordinator import db, plan_view  # noqa: E402
from coordinator import tools as registry  # noqa: E402
from worker_node import tool_client, tools  # noqa: E402
from worker_node.tool_models import DOCS, Function, ToolServer  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DASH = {"Authorization": "Bearer test-dashboard"}
PROGRAM = ToolServer(id="mine", name="Mine", command=[sys.executable, str(Path(tool_server.__file__))], key_name="MY_KEY",
                     functions=[Function(name="whoami", description="Who", arguments={"prefix": "string"}, required=["prefix"])])
ASK = "=== DOCS: flask | How do I return JSON? ==="


@pytest.fixture
def seen(monkeypatch):
    """Context7 without the network."""
    asked = []
    monkeypatch.setattr(tool_client, "_client", lambda server, key, quiet: (Client(tool_server.make(asked)), None))
    return asked


def installed(monkeypatch, *servers):
    monkeypatch.setattr(tools, "load", lambda path: list(servers))


def switch(client, repo_id, ids, code=200):
    reply = client.patch(f"/repos/{repo_id}", json={"tools": ids}, headers=DASH)
    assert reply.status_code == code, reply.text
    return reply.json()


def with_docs(client, node="pc"):
    repos.enable(client, node)
    with client.app.state.db.transaction() as conn:
        conn.execute("UPDATE nodes SET hardware = json_set(hardware, '$.tools', json(?)) WHERE node_id = ?",
                     (json.dumps([DOCS.public()]), node))


# --- the whole way ------------------------------------------------------------

def test_a_developer_asks_the_documentation_and_the_reviewer_is_told(client, app, tmp_path, monkeypatch, seen):
    repos.make_repo(tmp_path / "repos")
    installed(monkeypatch, DOCS)
    with_docs(client)
    rid = repos.register(client)
    assert client.get("/repos", headers=DASH).json()[0]["tools"] == []  # Off until the operator says so.
    switch(client, rid, ["docs"])
    run_id = repos.repo_run(client, rid)
    assert repos.detail(client, run_id)["tools"] == ["docs"]
    runner = repos.Runner(f"{ASK}\n=== READ: calc.py ===", ASK, repos.GOOD)
    repos.work(app, tmp_path, runner)
    first, second, third = runner.prompts
    assert "=== DOCS: library name" in first and "never put code" in first
    assert "[DOCS flask | How do I return JSON?]\nDocumentation of /pallets/flask:\nUse jsonify(x)." in second
    assert "[READ calc.py]" in second and "or a tool, not instructions" in second
    assert "asked this before" in third
    assert seen == [("resolve", "flask", "How do I return JSON?"), ("query", "/pallets/flask", "How do I return JSON?")]
    assert repos.detail(client, run_id)["tasks"][0]["status"] == "done"


def test_nothing_leaves_the_pc_unless_every_lock_is_open(client, app, tmp_path, monkeypatch, seen):
    repos.make_repo(tmp_path / "repos")
    with_docs(client)
    rid = repos.register(client)
    before = repos.repo_run(client, rid)  # Approved without the tool.
    switch(client, rid, ["docs"])
    installed(monkeypatch, DOCS)
    runner = repos.Runner(ASK, repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert "DOCS" not in runner.prompts[0] and repos.detail(client, before)["tools"] == [] and seen == []
    after = repos.repo_run(client, rid)
    switch(client, rid, [])  # Off counts from the next task on, also for a run approved with it.
    runner = repos.Runner(ASK, repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert repos.detail(client, after)["tools"] == ["docs"] and "DOCS" not in runner.prompts[0] and seen == []
    switch(client, rid, ["docs"])
    installed(monkeypatch)  # Removed from this PC.
    repos.repo_run(client, rid)
    runner = repos.Runner(ASK, repos.GOOD)
    repos.work(app, tmp_path, runner)
    assert "DOCS" not in runner.prompts[0] and seen == []


def test_a_task_that_was_taken_back_asks_nothing(client, app, tmp_path, monkeypatch, seen):
    repos.make_repo(tmp_path / "repos")
    installed(monkeypatch, DOCS)
    with_docs(client)
    rid = repos.register(client)
    switch(client, rid, ["docs"])
    repos.repo_run(client, rid)

    from worker_node.jobs import Jobs, LeaseLost
    runner, real = repos.Runner(ASK, repos.GOOD), Jobs.check

    def check(self, job):
        if any("DOCS" in p for p in runner.prompts):  # Compute was turned off while the model wrote.
            raise LeaseLost("compute is off")
        return real(self, job)
    monkeypatch.setattr(Jobs, "check", check)
    repos.work(app, tmp_path, runner)
    assert seen == [] and len(runner.prompts) == 1


# --- the coordinator's side ---------------------------------------------------

def test_only_an_installed_tool_can_be_switched_on(client):
    repos.enable(client)
    rid = repos.register(client)
    assert client.get("/tools", headers=DASH).json() == []
    assert "no PC has this tool" in switch(client, rid, ["docs"], 409)["detail"]
    with_docs(client)
    assert client.get("/tools", headers=DASH).json() == [{**DOCS.public(), "nodes": ["pc"]}]
    assert switch(client, rid, ["docs", "docs"])["tools"] == ["docs"]
    switch(client, rid, ["../x"], 422)
    client.patch(f"/repos/{rid}", json={"url": "https://github.com/me/x"}, headers=DASH)
    assert client.get("/repos", headers=DASH).json()[0]["tools"] == ["docs"]  # Another change keeps it.
    assert client.get("/tools", headers={"Authorization": "Bearer test-worker"}).status_code == 403


def test_what_a_worker_reports_is_checked_and_two_places_are_both_shown(client):
    for node, told in (("a", [DOCS.public(), {"id": "BAD ID", "name": "x"}, 5]), ("b", "nonsense"),
                       ("c", [{**DOCS.public(), "where": "elsewhere.example"}])):
        client.post("/nodes/register", json={"node_id": node, "hardware": {"tools": told}},
                    headers={"Authorization": "Bearer test-worker"})
    with client.app.state.db.transaction() as conn:
        [tool] = registry.offered(conn)
    assert tool.nodes == ["a", "c"] and tool.where == "mcp.context7.com, elsewhere.example"


# --- what a model may ask -----------------------------------------------------

def ask(box, kind, what):
    return asyncio.run(box.ask(kind, what))


def test_a_question_is_checked_before_it_is_sent(seen):
    box = tools.ToolBox([DOCS, PROGRAM], {}, ["docs", "mine"])
    for kind, what, reply in [
            ("DOCS", "flask | my key is sk-abcdefghijklmnopqrstuvwxyz123456", "key or password"),
            ("DOCS", "x" * 2001, "at most 2000"),
            ("TOOL", "mine.wipe {}", "no such tool"), ("TOOL", "docs.query-docs {}", "no such tool"),
            ("TOOL", "other.whoami {}", "no such tool"), ("TOOL", "mine.whoami", "missing: prefix"),
            ("TOOL", 'mine.whoami {"prefix": "a", "path": "/"}', "Not sent: it takes prefix"),
            ("TOOL", "mine.whoami {prefix}", "must be JSON")]:
        assert reply in ask(box, kind, what), what
    assert seen == []
    assert "=== TOOL: mine.whoami" in box.offer() and "prefix (string)" in box.offer() and "query-docs" not in box.offer()


def test_calls_that_a_model_invents_reach_the_right_tool():
    box = tools.ToolBox([DOCS, PROGRAM], {}, ["docs", "mine"])
    assert box.from_calls([("lookup_docs", {"library": "flask", "query": "json"}), ("mine.whoami", {"prefix": "a"}),
                           ("rm", {"path": "x"})]) == [("DOCS", "flask | json"), ("TOOL", 'mine.whoami {"prefix": "a"}')]


@pytest.mark.parametrize("found, library", [
    (tool_server.LIBRARY, "/pallets/flask"), ("See /org/lib/v2 for it", "/org/lib/v2"),
    ("Nothing. See https://context7.com/a/b", None)])
def test_the_library_is_read_from_the_first_answer(monkeypatch, found, library):
    asked = []
    monkeypatch.setattr(tool_client, "_client", lambda *_: (Client(tool_server.make(asked, found)), None))
    reply = ask(tools.ToolBox([DOCS], {}, ["docs"]), "DOCS", "flask")
    assert ([a[1] for a in asked if a[0] == "query"] or [None]) == [library]
    assert library is not None or reply == found


# --- real connections ---------------------------------------------------------

def test_a_program_gets_its_own_key_and_nothing_else(monkeypatch):
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "secret")
    offered = asyncio.run(tool_client.functions(PROGRAM))
    assert {f.name: ro for f, ro in offered} == {"resolve-library-id": True, "query-docs": True, "whoami": True,
                                                 "wipe": False, "broken": True}
    box = tools.ToolBox([PROGRAM], {"mine": "k1"}, ["mine"])
    assert ask(box, "TOOL", 'mine.whoami {"prefix": "I am "}') == "I am k1 None"
    assert ask(tools.ToolBox([PROGRAM.model_copy(update={"command": ["no-such-program"]})], {}, ["mine"]),
               "TOOL", 'mine.whoami {"prefix": "a"}') == "The tool did not answer. Go on without it."
    assert "reported a problem" in asyncio.run(tool_client.call(PROGRAM, None, "broken", {}))


def test_an_address_gets_the_key_in_its_header():
    import uvicorn
    headers, inner = [], tool_server.make().streamable_http_app(stateless_http=True)

    async def outer(scope, receive, send):
        if scope["type"] == "http":
            headers.append(dict(scope["headers"]).get(b"authorization"))
        await inner(scope, receive, send)

    server = uvicorn.Server(uvicorn.Config(outer, port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    local = ToolServer(id="web", name="Web", url=f"http://127.0.0.1:{port}/mcp")
    try:
        assert "Use jsonify" in asyncio.run(tool_client.call(local, "k2", "query-docs", {"libraryId": "/a/b", "query": "q"}))
    finally:
        server.should_exit = True
    assert set(headers) == {b"Bearer k2"} and local.public()["sends_out"] is False


# --- the owner's side ---------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"url": "http://example.com/mcp"}, {"url": "https://u:p@example.com/mcp"}, {"url": "https://example.com/mcp?key=1"},
    {"url": "https://a.example", "command": ["x"]}, {}, {"url": "file:///etc/passwd"}])
def test_unsafe_addresses_are_refused(change):
    with pytest.raises(ValueError):
        ToolServer(id="a", name="a", **change)


def test_the_file_survives_damage(tmp_path):
    file = tmp_path / "tools.json"
    assert tools.load(None) == tools.load(file) == []
    tools.save(file, [DOCS, PROGRAM])
    assert tools.load(file) == [DOCS, PROGRAM]
    file.write_text("{")
    assert tools.load(file) == []


@pytest.fixture
def setup(tmp_path, monkeypatch):
    if sys.platform != "win32":  # Only the encryption is Windows' own; the rest is tested everywhere.
        fake = types.ModuleType("worker_app.windows")
        fake.NAME, fake.protect, fake.unprotect = "x", lambda b: b[::-1], lambda b: b[::-1]
        monkeypatch.setitem(sys.modules, "worker_app.windows", fake)
        monkeypatch.setattr(worker_app, "windows", fake, raising=False)
    from worker_app import settings, tool_setup
    changes = []
    store = settings.Store(tmp_path / "app")
    return store, tool_setup.ToolSetup(store, lambda: changes.append(1)), changes


def test_the_owner_adds_and_removes_tools(setup, seen):
    store, tool, changes = setup
    do = tool.actions()
    do["/tools/docs"]({"key": "ctx7sk-1"})
    assert tool.state() == [{**DOCS.public(), "key": True}] and store.tool_keys() == {"docs": "ctx7sk-1"}
    assert json.loads(store.environment()["WORKER_TOOL_KEYS"]) == {"docs": "ctx7sk-1"}
    assert "ctx7sk-1" not in store.tools_file.read_text()
    with pytest.raises(ValueError, match="already a tool"):
        do["/tools/look"]({"name": "docs", "target": "https://a.example"})
    offered = do["/tools/look"]({"name": "My notes", "target": '"C:\\Program Files\\n.exe" --dir C:\\x', "key": "k", "key_name": "NOTES"})
    assert [f["name"] for f in offered["functions"] if not f["read_only"]] == ["wipe"]
    with pytest.raises(ValueError, match="Tick"):
        do["/tools/add"]({"functions": ["wipe"]})  # Marked as changing things: refused, not only hidden.
    do["/tools/add"]({"functions": ["wipe", "whoami"]})
    added = tools.load(store.tools_file)[1]
    assert (added.id, added.command, [f.name for f in added.functions]) == ("my-notes", ["C:\\Program Files\\n.exe", "--dir", "C:\\x"], ["whoami"])
    assert added.public()["where"].startswith("a program on the PC (") and "--dir" not in json.dumps(added.public())
    do["/tools/remove"]({"id": "docs"})
    assert [t["id"] for t in tool.state()] == ["my-notes"] and store.tool_keys() == {"my-notes": "k"} and len(changes) == 3


def test_a_tool_that_does_not_answer_is_not_stored(setup):
    store, tool, changes = setup
    with pytest.raises(ValueError, match="not installed"):
        tool.actions()["/tools/look"]({"name": "x", "target": "no-such-program-here"})
    assert not store.tools_file.exists() and not changes and "WORKER_TOOL_KEYS" not in os.environ


# --- the pages ----------------------------------------------------------------

def js(file, expression):
    done = subprocess.run(["node", "-e", f"const M = require({json.dumps(str(ROOT / file))}); "
                           f"console.log(JSON.stringify({expression}))"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_dashboard_lists_tools_and_warns_about_private_repos():
    tool = {**DOCS.public(), "nodes": ["pc"]}
    listed = [{"repo_id": "a", "name": "app", "tools": ["docs", "gone"], "allow_cloud_review": False}, {"repo_id": "b", "name": "b"}]
    docs, gone = js("dashboard/tools.js", f"M.cards({json.dumps([tool])}, {json.dumps(listed)})")
    assert docs["about"] == "Questions go to mcp.context7.com. Installed on pc." and [r["on"] for r in docs["repos"]] == [True, False]
    assert gone["about"] == "No PC has this tool now."  # It can still be switched off.
    assert js("dashboard/tools.js", f"M.next({json.dumps(listed[0])}, 'gone', false)") == ["docs"]
    ask = "M.question({sendsOut: %s, name: 'Docs'}, {name: 'app', allow_cloud_review: %s})"
    assert "stay on your PCs" in js("dashboard/tools.js", ask % ("true", "false"))
    assert js("dashboard/tools.js", ask % ("true", "true")) is js("dashboard/tools.js", ask % ("false", "false")) is None


def test_the_approval_card_and_its_digest_name_the_tools(client):
    repos.enable(client)
    with_docs(client)
    rid = repos.register(client)
    for ids in ([], ["docs"]):
        switch(client, rid, ids)
        run_id = repos.repo_run(client, rid, auto_fan_out=False)
        plan = {"run_id": run_id, "requires_approval": True, "sub_loops": [{"sub_loop_id": "a", "goal": "g"}]}
        assert client.post(f"/runs/{run_id}/loop-schema", json=plan, headers=DASH).status_code == 201
        held = client.get(f"/runs/{run_id}/loop-schema", headers=DASH).json()
    assert held["repo"]["tools"] == [{"id": "docs", "name": "Documentation lookup", "where": "mcp.context7.com", "sends_out": True}]
    assert "Tools: Documentation lookup (questions go to mcp.context7.com)." in js("dashboard/plan-card.js", f"M.model({json.dumps(held)}).about")
    with client.app.state.db.transaction() as conn:  # The same run with and without the tool.
        with_tool = plan_view.digest(db.run_row(conn, run_id))
        conn.execute("UPDATE runs SET tools = '[]' WHERE run_id = ?", (run_id,))
        assert plan_view.digest(db.run_row(conn, run_id)) != with_tool == held["digest"]


def test_the_panel_says_what_a_tool_does():
    assert js("worker_app/tools.js", f"M.about({json.dumps({**DOCS.public(), 'key': True})})") == \
        "Questions go to mcp.context7.com, with your key. Can use: resolve-library-id, query-docs."
    assert "cannot be added" in js("worker_app/tools.js", "M.lookText([{read_only: false}])")
