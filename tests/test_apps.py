"""The assistant starts a repo's app and looks at it: only the owner's command, only that address, and nothing stays behind."""
import asyncio
import base64
import json
import os
import socket
import sys
from pathlib import Path

import pytest
from repo_helpers import make_repo, sh
from test_assistant import cmd, work
from test_cloud_routing import env, get  # noqa: F401 (env is a fixture)
from test_desk import on
from test_workspaces import CHECK, desk  # noqa: F401 (desk is a fixture)

from coordinator.requests import DeskJob
from worker_node import apps
from worker_node import workspace as steps
from worker_node.config import WorkerSettings

TRY = cmd("try_app", place="demo", steps=["click Save"])
SERVER = '''import http.server, os, sys
print("serving", sorted(k for k in os.environ if "TOKEN" in k), flush=True)
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''
PAGE = '''<title>Demo</title><label>Name <input id=n></label><button onclick="document.getElementById('o').textContent='Hello '+n.value">Save</button><p id=o></p>
<img src="https://example.com/x.png"><script>console.error("a bad thing"); fetch("/missing"); fetch("http://127.0.0.1:%d/").catch(()=>{})</script>'''
FAKE = '''import json, sys, urllib.request
job = json.load(open(sys.argv[1]))
text = urllib.request.urlopen(job["address"]).read().decode()
json.dump({"title": "Demo", "at": "/", "steps": [s + ": done" for s in job["steps"]], "errors": ["boom"], "blocked": [], "controls": ["button: Save"],
           "text": text, "shot": "c2hvdA=="}, open(sys.argv[2], "w"))'''


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    make_repo(tmp_path / "repos")
    repo, port = tmp_path / "repos" / "demo", free()
    (repo / "serve.py").write_text(SERVER)
    (repo / "index.html").write_text(PAGE % free())
    (repo / ".gitignore").write_text("node_modules\n")
    sh(repo, "add", "."), sh(repo, "commit", "-qm", "app")
    monkeypatch.setenv("WORKER_AUTH_TOKEN", "secret")
    monkeypatch.setattr(apps, "browser", lambda: Path(sys.executable))
    monkeypatch.setattr(apps, "START_SECONDS", 8)

    class Pc:
        folder, settings = repo, {}

        def start(self, command=None, use=port, **more):
            app = {"demo": {"command": command or f'"{sys.executable}" serve.py {use}', "port": use}}
            settings = WorkerSettings(coordinator_url="http://x", worker_auth_token="t", node_id="pc", repos_root=repo.parent, apps=json.dumps(app))
            job = DeskJob(**{"kind": "try", "repo": "demo", "ref": "main", "branch": "wip/0123456789abcdef/assistant", **more})
            found = asyncio.run(steps.do(settings, job))
            assert not apps._answers(use) and "wip/" not in sh(repo, "branch", "-a")  # Nothing stays behind.
            return found
    Pc.port = port
    return Pc()


@pytest.fixture
def probe(tmp_path, monkeypatch):
    fake = tmp_path / "page_probe.py"
    fake.write_text(FAKE)
    monkeypatch.setattr(apps, "__file__", str(tmp_path / "apps.py"))


def test_it_starts_looks_and_ends(pc, probe):
    (pc.folder / "node_modules" / "x").mkdir(parents=True)
    (pc.folder / "node_modules" / "x" / "keep.txt").write_text("mine")
    text, state = pc.start(steps=["click Save"])
    assert "Page: Demo at /" in text and "Step 1: click Save: done" in text and "boom" in text and "serving []" in text  # No token in its environment.
    assert state.shot == "c2hvdA==" and state.files == []
    assert (pc.folder / "node_modules" / "x" / "keep.txt").read_text() == "mine"  # Only the link was removed.
    assert not list(pc.folder.parent.glob(".agent-worktrees/*/node_modules"))


def test_what_goes_wrong_is_said(pc, probe):
    ended, state = pc.start(command=f'"{sys.executable}" -c "print(41+1); raise SystemExit(3)"')
    assert "ended at once" in ended and "42" in ended and state is None
    assert "is not known" in pc.start(steps=["evaluate alert(1)"])[0]
    assert "is not known" in pc.start(steps=["open https://example.com"])[0]
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        settings = WorkerSettings(coordinator_url="http://x", worker_auth_token="t", node_id="pc", repos_root=pc.folder.parent,
                                  apps=json.dumps({"demo": {"command": sys.executable, "port": port}}))
        job = DeskJob(kind="try", repo="demo", ref="main", branch="wip/0123456789abcdef/assistant")
        assert "already answers" in asyncio.run(steps.do(settings, job))[0]
        assert "has not allowed" in asyncio.run(steps.do(settings.model_copy(update={"apps": None}), job))[0]


def test_an_app_that_never_answers_is_ended(pc, probe, monkeypatch):
    monkeypatch.setattr(apps, "START_SECONDS", 1)
    assert "did not answer" in pc.start(command=f'"{sys.executable}" -c "import time; time.sleep(60)"')[0]


@pytest.mark.skipif(not os.environ.get("TEST_BROWSER_PYTHON"), reason="needs a Python with Playwright in TEST_BROWSER_PYTHON")
def test_a_real_browser(pc, monkeypatch):
    monkeypatch.setattr(apps, "browser", lambda: Path(os.environ["TEST_BROWSER_PYTHON"]))
    text, state = pc.start(steps=["fill Name: Ann", "click Save"])
    print(text)
    assert "Hello Ann" in text and "a bad thing" in text and "404 for /missing" in text and "button: Save" in text and "field: Name" in text
    assert "example.com" in text and "127.0.0.1" in text.split("Not loaded")[1].splitlines()[0]
    assert base64.b64decode(state.shot)[:2] == b"\xff\xd8" and len(state.shot) < apps.MAX_SHOT
    assert "did not work" in pc.start(steps=["click Nothing"], phone=True)[0]


def test_settings_refuse_a_bad_entry():
    for bad in ('{"demo": {"command": "x"}}', '{"demo": {"command": "x", "port": 80}}', '[1]', '{"demo": {"command": "x", "port": 3000, "env": "A"}}'):
        with pytest.raises(ValueError):
            WorkerSettings(coordinator_url="http://x", worker_auth_token="t", node_id="pc", apps=bad)
    with pytest.raises(ValueError, match="not found"):
        apps.argv("no-such-program --x")


def test_the_whole_way(desk, probe, tmp_path):  # noqa: F811
    desk.ask("Look at the app")
    assert "try_app" not in desk.model(TRY).prompts[0]  # Nobody allowed it on a PC.
    assert "not allowed on pc" in desk.model("I may not.").prompts[0]
    on(desk.client, desk=3, repos=["demo"], apps=["demo"])
    (desk.repo / "serve.py").write_text(SERVER)
    (desk.repo / "index.html").write_text("Hi there")
    sh(desk.repo, "add", "."), sh(desk.repo, "commit", "-qm", "app")
    desk.ask("Look again")
    assert "try_app" in desk.model(CHECK).prompts[0]
    desk.say("chat")
    desk.pc()
    desk.model(TRY)
    work(desk.app)
    permit = desk.permits()[0]  # A kind of its own: allowing checks did not cover it.
    assert permit["title"] == "May the assistant start the app of demo and look at it?" and permit["text"] == "click Save"
    desk.say("once")
    port, real = free(), apps.browser
    apps.browser = lambda: Path(sys.executable)
    try:
        desk.pc(apps=json.dumps({"demo": {"command": f'"{sys.executable}" serve.py {port}', "port": port}}))
    finally:
        apps.browser = real
    assert "Hi there" in desk.model("It says hi.").prompts[0]
    space = desk.spaces()[0]
    assert space["picture"] == "now" and space["files"] == []
    assert get(desk.client, f"/assistant/workspaces/{space['workspace_id']}/picture") == {"jpeg": "c2hvdA=="}
    assert "Started the app" in space["log"][-1]["what"]
    from conftest import DASH
    assert desk.client.delete(f"/assistant/chats/{desk.chat['chat_id']}", headers=DASH).status_code == 204  # Nothing to decide.
    assert get(desk.client, f"/assistant/workspaces/{space['workspace_id']}/picture") == {"jpeg": ""}
