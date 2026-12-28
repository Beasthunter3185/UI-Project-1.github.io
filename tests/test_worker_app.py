"""The worker app: pairing with a real coordinator, the supervised worker, and the panel's locks."""
import http.client
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from conftest import DASH

from coordinator.config import Settings
from coordinator.main import create_app
from coordinator.node_load import Load
from worker_node import load

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

from worker_app import pairing, setup_steps, windows  # noqa: E402
from worker_app.panel import Panel  # noqa: E402
from worker_app.settings import Store  # noqa: E402
from worker_app.supervisor import Supervisor  # noqa: E402


def until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.1)
    raise AssertionError("timed out")


@pytest.fixture
def ollama():
    class Fake(BaseHTTPRequestHandler):
        def do_GET(self):
            models = {"/api/tags": [{"name": "tiny:latest", "size": 2 * 1024**3}, {"name": "big:cloud", "size": 1}],
                      "/api/ps": []}[self.path]
            body = json.dumps({"models": models}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def hub(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(Settings(worker_auth_token=None, dashboard_auth_token="test-dashboard"),
                     db_path=tmp_path / "state.db", runs_root=tmp_path / "runs")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    until(lambda: server.started)
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=DASH) as client:
        yield client
    server.should_exit = True


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "app")


@pytest.fixture
def panel(store, monkeypatch):
    monkeypatch.setattr(pairing, "tailscale", lambda: {"BackendState": "Running"})
    supervisor = Supervisor(store)
    made = Panel(store, supervisor)
    yield made
    made.quitting.set()
    made.server.shutdown()
    supervisor.close()


class Page:
    def __init__(self, panel):
        self.panel, self.cookie = panel, None
        self.origin = f"http://127.0.0.1:{panel.port}"

    def call(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.panel.port, timeout=30)
        sent = {"Host": f"127.0.0.1:{self.panel.port}", "Origin": self.origin}
        if self.cookie:
            sent["Cookie"] = self.cookie
        conn.request(method, path, json.dumps(body or {}) if method == "POST" else None, sent | headers)
        reply = conn.getresponse()
        text = reply.read().decode()
        if reply.headers.get("Set-Cookie"):
            self.cookie = reply.headers["Set-Cookie"].split(";")[0]
        return reply.status, json.loads(text) if text.startswith("{") else text

    def open(self):
        return self.call("GET", self.panel.link().split(str(self.panel.port))[1])[0]


def test_from_setup_to_a_working_pc_and_shut_out_again(hub, store, panel, ollama):
    page = Page(panel)
    assert page.open() == 303
    store.save(ollama_url=ollama)
    status, state = page.call("POST", "/ask", {"coordinator_url": str(hub.base_url), "node_id": "laptop"})
    assert status == 200 and state["code"], state
    waiting = hub.get("/enroll").json()[0]
    assert waiting["code"] == state["code"] and waiting["node_id"] == "laptop"  # The same on both screens.
    assert hub.post(f"/enroll/{waiting['request_id']}/approve", json={"roles": ["developer"]}).status_code == 204
    until(lambda: store.choices.paired)
    assert page.call("POST", "/save", {"default_model": "tiny:latest"})[0] == 200
    node = until(lambda: next((n for n in hub.get("/nodes").json() if n["online"]), None))
    assert node["access"] == "own" and node["node_id"] == "laptop"
    until(lambda: page.call("GET", "/state")[1]["worker"].get("connected"))
    child = panel.supervisor._child
    page.call("POST", "/pause", {"on": True})
    assert child.poll() == 0 and not panel.supervisor.running  # Ended by itself, not killed.
    assert "leases released" in "\n".join(panel.supervisor.log_tail())
    page.call("POST", "/pause", {"on": False})
    until(lambda: panel.supervisor.state.get("connected"))
    hub.post("/nodes/laptop/withdraw")
    panel.supervisor.update(restart=True)  # Else it notices at the next heartbeat.
    until(lambda: panel.supervisor.refused)
    token = store.token()
    for file in store.folder.glob("*"):
        assert token.encode() not in file.read_bytes(), file.name


def test_the_panel_opens_only_through_the_launcher(panel):
    page = Page(panel)
    for path in ("/", "/state", "/panel.js", "/open?key=guess", "/open"):
        assert page.call("GET", path)[0] == 403, path
    assert page.call("POST", "/pause", {"on": True})[0] == 403
    assert page.call("POST", "/link", **{"X-Secret": "guess"})[0] == 403
    link = page.call("POST", "/link", **{"X-Secret": panel.secret})[1]["url"].split(str(panel.port))[1]
    assert page.call("GET", link)[0] == 303 and page.call("GET", "/state")[0] == 200
    again = Page(panel)
    assert again.call("GET", link)[0] == 403  # Once only.
    assert page.call("GET", "/", Host=f"evil.example:{panel.port}")[0] == 403  # A name pointed at this PC.
    page.origin = "https://evil.example"
    assert page.call("POST", "/pause", {"on": True})[0] == 403
    assert not panel.store.choices.paused


def test_bad_values_are_refused_and_not_saved(panel, store, tmp_path):
    page = Page(panel)
    page.open()
    store.save(coordinator_url="http://127.0.0.1:9")
    for body in ({"hours": "25-3"}, {"hours": "night"}, {"repos_root": "relative"}):
        assert page.call("POST", "/save", body)[0] == 422, body
    assert store.choices.hours == "" and page.call("POST", "/save", {"hours": "22-7", "repos_root": str(tmp_path / "new")})[0] == 200
    assert (tmp_path / "new").is_dir() and Store(store.folder).choices.hours == "22-7"
    for path, body in (("/install", {"program": "calc"}), ("/pull", {"model": "x; calc"}), ("/pull", {"model": "big:cloud"}),
                       ("/pull", {"model": "a:7b-cloud"}), ("/ask", {"coordinator_url": "http://127.0.0.1:9", "node_id": "pc"})):
        assert page.call("POST", path, body)[0] == 422, body
    assert page.call("POST", "/save", {"node_id": "other", "paired": True})[0] == 200
    assert not store.choices.paired and store.choices.node_id != "other"


@pytest.fixture
def page(panel):
    made = Page(panel)
    made.open()
    return made


def test_choosing_a_folder_fills_in_the_one_around_a_repo(page, store, tmp_path, monkeypatch):
    (tmp_path / "repos" / "demo" / ".git").mkdir(parents=True)
    picked = [str(tmp_path / "repos" / "demo"), str(tmp_path / "repos"), ""]
    monkeypatch.setattr(windows, "choose_folder", lambda start: picked.pop(0))
    wanted = {"folder": str(tmp_path / "repos"), "repos": ["demo"]}
    assert page.call("POST", "/choose-folder", {"start": ""})[1] == {**wanted, "inside": True}
    assert page.call("POST", "/choose-folder", {})[1] == {**wanted, "inside": False}
    assert page.call("POST", "/choose-folder", {})[1] == {"folder": ""}
    assert store.choices.repos_root == ""  # Nothing is stored before Save.


def test_apps_and_folders_are_allowed_in_the_panel(page, store, tmp_path):
    (tmp_path / "repos" / "site" / ".git").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    store.save(coordinator_url="http://127.0.0.1:9", repos_root=str(tmp_path / "repos"))
    store.new_token()
    assert page.call("GET", "/state")[1]["apps"]["repos"] == ["site"]
    good = {"repo": "site", "command": "python -m http.server 8123", "port": "8123"}
    for bad in ({"repo": "other"}, {"command": ""}, {"command": "no-such-program x"}, {"port": "80"}, {"port": "x"}):
        assert page.call("POST", "/apps/add", {**good, **bad})[0] == 400
    assert page.call("POST", "/apps/add", good)[0] == 200
    assert page.call("POST", "/folders/add", {"name": "notes", "folder": str(tmp_path / "notes")})[0] == 200
    env = store.environment()
    assert json.loads(env["WORKER_APPS"]) == {"site": {"command": good["command"], "port": 8123}} and "notes" in env["WORKER_FOLDERS"]
    page.call("POST", "/apps/remove", {"repo": "site"})
    assert page.call("GET", "/state")[1]["apps"]["apps"] == [] and "WORKER_APPS" not in store.environment()


def test_environment_and_models(store, ollama):
    store.save(coordinator_url="http://127.0.0.1:9", default_model="m", repos_root="")
    store.new_token()
    env = store.environment()
    assert env["WORKER_AUTH_TOKEN"] == store.token() and "WORKER_ALLOW_CHECKS" not in env
    assert env["WORKER_OUTPUT_DIR"].startswith(str(store.folder)) and env["WORKER_YIELD_GPU"] == "1"
    assert setup_steps.models(ollama) == ["tiny:latest"] and setup_steps.models("http://127.0.0.1:9") is None
    assert [setup_steps.suggested(mb)["name"] for mb in (20464, 12282, 8192, None)] == [
        "qwen2.5-coder:14b", "qwen2.5-coder:14b", "qwen2.5-coder:7b", "llama3.2:3b"]
    assert windows.unprotect(windows.protect(b"x")) == b"x"


def test_the_context_size_is_checked_and_passed_on(store):
    store.save(coordinator_url="http://127.0.0.1:9", context_tokens="32768")
    store.new_token()
    assert store.environment()["WORKER_CONTEXT_TOKENS"] == "32768"
    for bad in ("lots", "100"):
        with pytest.raises(ValueError, match="context tokens"):
            store.save(context_tokens=bad)
    assert Store(store.folder).choices.context_tokens == "32768"  # A bad value was not stored.
    store.save(context_tokens="")
    assert "WORKER_CONTEXT_TOKENS" not in store.environment()


class Rules:
    hours, pause_on_battery, yield_gpu = None, True, True


def test_when_a_pc_leaves_work_alone():
    free = Load(gpu_total_mb=12000, gpu_other_mb=1500, on_battery=False)
    assert load.waiting(free, Rules, 9000) is None and load.waiting(None, Rules, 9000) is None
    assert "graphics" in load.waiting(free.model_copy(update={"gpu_other_mb": 8000}), Rules, 9000)
    assert load.waiting(free.model_copy(update={"gpu_other_mb": 8000}), Rules, 20000) is None  # Never fits anyway.
    assert "battery" in load.waiting(free.model_copy(update={"on_battery": True}), Rules, 9000)
    for hours, hour, inside in (("22-7", 23, True), ("22-7", 6, True), ("22-7", 7, False), ("9-17", 12, True), ("9-17", 17, False), (None, 3, True)):
        assert load.within(hours, datetime(2026, 1, 1, hour)) is inside, (hours, hour)
    assert load.measure(8000, 0, Path.cwd()).disk_free_gb > 0


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_panel_texts_under_node():
    script = """
const P = require(process.argv[1]), assert = require("assert");
const s = (c, more) => P.summary({ choices: { paired: true, default_model: "m", paused: false, ...c }, running: true, worker: { connected: true, compute: true }, ...more })[0];
assert.deepStrictEqual([s({ paired: false }), s({}, { refused: true }), s({ default_model: "" }), s({ paused: true }), s({}, { running: false }),
  s({}, { worker: { connected: true } }), s({}), s({}, { worker: { connected: true, compute: true, load: { waiting: "x" } } })],
  ["Not connected", "Refused", "No model", "Paused", "Connecting", "Ready, compute off", "Ready for work", "Waiting"]);
"""
    folder = Path(windows.__file__).parent
    done = subprocess.run(["node", "-e", script, str(folder / "panel.js")], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    code, page = (folder / "panel.js").read_text(encoding="utf-8"), (folder / "panel.html").read_text(encoding="utf-8")
    assert "innerHTML" not in code and set(re.findall(r'\$\("(\w+)"\)', code)) <= set(re.findall(r'id="(\w+)"', page))


def test_the_setup_carries_no_secret_and_keeps_quiet():
    root = Path(windows.__file__).parents[1]
    setup = (root / "apps/worker/setup.iss").read_text(encoding="utf-8")
    sources = re.findall(r'^Source: "([^"]+)"', setup, re.M)
    assert sources and all(s == "app.ico" or s.startswith((r"..\..\build\worker", r"..\..\dist\CommandCenter.exe")) for s in sources)
    assert all("skipifsilent" in line for line in setup.splitlines() if "postinstall" in line)
    build = (root / "apps/worker/build.py").read_text(encoding="utf-8")
    assert "dashboard_config" not in build and '"git", "ls-files"' in build
