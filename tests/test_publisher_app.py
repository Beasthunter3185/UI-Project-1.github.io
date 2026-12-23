"""Publisher.exe's side of the publisher: settings through the input, and a clean stop."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from coordinator.config import Settings
from coordinator.main import create_app

ROOT = Path(__file__).parents[1]


@pytest.fixture
def hub(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(Settings(worker_auth_token="w", dashboard_auth_token="d", publisher_auth_token="own-token"),
                     db_path=tmp_path / "state.db", runs_root=tmp_path / "runs")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": "Bearer d"}) as client:
        while not server.started:
            time.sleep(0.05)
        yield client
    server.should_exit = True


def begin(hub, tmp_path, own="own-token"):
    (tmp_path / "répos").mkdir()
    env = {k: v for k, v in os.environ.items() if "TOKEN" not in k and k != "COORDINATOR_URL"}
    child = subprocess.Popen([sys.executable, "-u", "-m", "publisher", "--app"], cwd=ROOT, env=env,
                             stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    child.stdin.write(json.dumps({"url": str(hub.base_url), "own": own, "root": str(tmp_path / "répos"),
                                  "token": "github-secret", "state": str(tmp_path / "state")}).encode() + b"\n")
    child.stdin.flush()
    return child


def test_runs_until_its_window_closes(hub, tmp_path):
    child = begin(hub, tmp_path)
    end = time.monotonic() + 15
    while not hub.get("/publish").json()["online"]:
        assert time.monotonic() < end and child.poll() is None
        time.sleep(0.1)
    child.stdin.close()
    assert child.wait(10) == 0
    said = child.stderr.read().decode()
    assert "Ready" in said and "github-secret" not in said and "own-token" not in said


def test_a_refused_token_ends_it_with_a_reason(hub, tmp_path):
    child = begin(hub, tmp_path, own="wrong")
    assert child.wait(15) == 1 and "PUBLISHER_AUTH_TOKEN" in child.stderr.read().decode()
    child.stdin.close()


def test_the_window_keeps_tokens_out_of_commands_and_files():
    code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "apps/publisher").glob("*.cs"))
    assert '"-u -m publisher --app")' in code and "EnvironmentVariables" not in code
    assert code.count("File.WriteAllLines") == 1 and "ProtectedData.Protect" in code
    assert re.search(r'if \(remember\.Checked\) values\["github"\]', code)
