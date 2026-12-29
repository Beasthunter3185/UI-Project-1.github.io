"""The real page in a real browser, in front of a real coordinator. The other dashboard tests call single functions; only this one
notices a script that does not load, a button that does nothing, or a page that shows something else than what happened."""
import json
import os
import socket
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from conftest import DASH, WORKER
from test_swarm_loop import FakeRunner, work

from coordinator.config import Settings
from coordinator.main import create_app
from dashboard import server

PLAYWRIGHT = os.environ.get("TEST_BROWSER_PYTHON")
pytestmark = pytest.mark.skipif(not PLAYWRIGHT, reason="needs a Python with Playwright in TEST_BROWSER_PYTHON")

CODE = "### app/main.py\n```python\nprint('hello')\n```\n"


@pytest.fixture(scope="module")
def walk(tmp_path_factory):
    folder = tmp_path_factory.mktemp("page")
    app = create_app(Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard"), db_path=folder / "state.db", runs_root=folder / "runs")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    coordinator = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=coordinator.run, daemon=True)
    thread.start()
    while not coordinator.started:
        time.sleep(0.02)
    config = {"coordinator_url": f"http://127.0.0.1:{port}", "auth_header": "Authorization", "auth_value": DASH["Authorization"], "poll_interval_ms": 500}
    page = Path(server.__file__).with_name("index.html").read_bytes()
    dashboard = ThreadingHTTPServer(("127.0.0.1", 0), server.build_handler(config, page, server.load_assets()))
    threading.Thread(target=dashboard.serve_forever, daemon=True).start()
    http = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=DASH, trust_env=False)
    http.post("/nodes/register", json={"node_id": "pc", "roles": ["developer"]}, headers=WORKER)
    http.post("/nodes/pc/compute", json={"enabled": True})
    http.patch("/nodes/pc/roles", json={"roles": ["developer", "tester"]}).raise_for_status()
    http.post("/runs", json={"topic": "Finished work", "chain_reviews": False}).raise_for_status()
    work(app, folder, runner=FakeRunner(CODE))
    http.post("/runs", json={"topic": "Stopped work"}).raise_for_status()
    work(app, folder, runner=FakeRunner(CODE))
    work(app, folder, runner=FakeRunner("PROBLEMS:\n1. It greets nobody.\nVERDICT: BLOCK"))
    for title in ("Second", "First"):
        plan = f"/schematics/{http.post('/schematics', json={'title': f'{title} plan'}).json()['session_id']}/draft"
        for version, goal in enumerate(("Goal one", f"{title} goal two")):
            http.put(plan, json={"base_version": version, "draft": {"parts": [{"id": "api", "goal": goal}]}}).raise_for_status()
    repo = http.post("/repos", json={"name": "demo", "root_path": "demo"}).json()["repo_id"]
    plan = f"/schematics/{http.post('/schematics', json={'title': 'Bug plan', 'repo_id': repo}).json()['session_id']}"
    http.put(plan + "/draft", json={"base_version": 0, "draft": {"parts": [{"id": "login", "goal": "It logs out at once", "checks": ["pytest"]}]}}).raise_for_status()
    planned = http.post("/runs", json={"topic": "Planned work", "auto_fan_out": False}).json()["run_id"]
    http.post(f"/runs/{planned}/loop-schema", json={"run_id": planned, "requires_approval": True, "sub_loops": [{"sub_loop_id": "api", "goal": "Add it"}]}).raise_for_status()
    steps = subprocess.Popen([PLAYWRIGHT, str(Path(__file__).with_name("browser_steps.py")), f"http://127.0.0.1:{dashboard.server_address[1]}/"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        first = steps.stdout.readline()
        assert first, steps.stderr.read()[-3000:]
        facts = {"runs": http.get("/runs").json(), "planned": http.get(f"/runs/{planned}").json(), "node": http.get("/nodes").json()[0]}
        coordinator.should_exit = True
        thread.join(10)
        rest, errors = steps.communicate("stopped\n", timeout=60)
        assert rest, errors[-3000:]
        yield {**json.loads(first), **json.loads(rest), **facts}
    finally:
        steps.kill()
        coordinator.should_exit = True
        dashboard.shutdown()
        http.close()


def test_every_tab_opens_alone_and_nothing_fails_to_load(walk):
    assert walk["errors"] == []
    assert len(walk["tabs"]) == 7 and all(t["shown"] == 1 and t["text"] > 10 for t in walk["tabs"].values()), walk["tabs"]


def test_start_now_really_starts_a_run(walk):
    assert "Say what" in walk["empty"] and "Still reading" in walk["early"]
    assert [r["topic"] for r in walk["runs"]].count('Greeting <img src=x onerror="window.hit=1"> page') == 1


def test_a_finished_run_hands_over_its_code_and_a_stopped_one_does_not(walk):
    assert walk["zip"] == {"app/main.py": "print('hello')\n"} and not walk["finished"]["unblock"] and "Unblock" not in walk["finished"]["next"]
    assert "press Unblock" in walk["stopped"]["next"] and "Download" not in walk["stopped"]["code"]


def test_a_run_that_is_tapped_during_a_refresh_is_opened(walk):
    assert walk["tapped"] == "Finished work"


def test_a_plan_is_never_lost_without_a_question(walk):
    plan = walk["plan"]
    assert plan["goal"] == "First goal two" and "version 2" in plan["version"]
    assert plan["after_poll"] == plan["after_no"] == plan["after_reload"] == "Typed by hand"
    assert sum("unsaved changes" in q for q in walk["asked"]) >= 3, walk["asked"]
    assert plan["brought_back"] == "Goal one" and plan["other"] == "Second goal two"


def test_a_part_can_be_marked_as_fixing_a_bug(walk):
    assert walk["bug"] == [False, True] and "a new test is written that must fail on the code as it is" in walk["bug_card"]


def test_text_from_outside_is_shown_and_never_run(walk):
    assert "<img src=x" in walk["list"] and walk["hit"] == 0


def test_the_open_run_shows_its_parts(walk):
    assert "developer" in walk["timeline"].lower(), walk["timeline"]
    assert walk["cut_off"] is None  # A script error while drawing looks like a lost connection.


def test_approve_and_the_compute_switch_do_what_they_say(walk):
    assert [t["role"] for t in walk["planned"]["tasks"]] == ["developer"]
    assert walk["node"]["compute_enabled"] is False


def test_nothing_sticks_out_on_a_phone(walk):
    assert set(walk["wide"].values()) == {375}, walk["wide"]


def test_the_page_says_when_the_coordinator_is_gone(walk):
    assert "Not connected since" in walk["stale"] and "Showing old data" in walk["stale"]
