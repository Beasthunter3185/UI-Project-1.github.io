"""The voice's way from a PC to a device: a real coordinator, the worker app's link and the mouth's own loop."""
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from conftest import DASH
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus
from websockets.sync.client import connect

from coordinator import db, enroll, speech_text, voice_relay
from coordinator.config import Settings
from coordinator.main import create_app
from dashboard import server as dashboard
from worker_app.voice import VoicePart

ROOT = Path(__file__).resolve().parents[1]


def until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


class Hub:
    def __init__(self, app, port):
        self.app, self.ws = app, f"ws://127.0.0.1:{port}"
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=DASH, trust_env=False)
        with app.state.db.transaction() as conn:
            for node in ("laptop", "desktop"):
                db._insert(conn, "node_tokens", {"node_id": node, "token_hash": enroll.hash_token(node + "-token"), "created_at": 1.0})
            db._insert(conn, "assistant_chats", {"chat_id": "c1", "title": "t", "created_at": 1.0, "updated_at": 1.0})

    def answer(self, text, status="done"):
        with self.app.state.db.transaction() as conn:
            conn.execute("DELETE FROM assistant_messages")
            db._insert(conn, "assistant_messages", {"chat_id": "c1", "role": "assistant", "status": status, "content": text, "created_at": 1.0})
            return conn.execute("SELECT MAX(message_id) FROM assistant_messages").fetchone()[0]

    def link(self, node, token):
        return connect(f"{self.ws}/voice/link/{node}", additional_headers={"Authorization": f"Bearer {token}"}, proxy=None)

    def device(self):
        ws = connect(f"{self.ws}/live", proxy=None).__enter__()
        ws.send(json.dumps({"ticket": self.http.post("/voice/ticket", json={}).json()["ticket"]}))
        return ws

    def mouths(self):
        return [m["node_id"] for m in self.http.get("/voice").json()["mouths"]]


@pytest.fixture
def hub(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(Settings(worker_auth_token="test-worker", dashboard_auth_token="test-dashboard"),
                     db_path=tmp_path / "state.db", runs_root=tmp_path / "runs")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until(lambda: server.started)
    made = Hub(app, port)
    yield made
    made.http.close()
    server.should_exit = True
    thread.join(5)


@pytest.fixture
def pc(hub):
    made = []

    def start(node, rank, token=None, part="mouth"):
        name = "ears" if part == "ears" else node + "-voice"
        part = VoicePart(part, lambda: [sys.executable, str(ROOT / "tests/voice_program.py"), name, str(rank)],
                         lambda: (f"{hub.ws}/voice/link/{node}", token or node + "-token"), ROOT, wait=0.2)
        made.append(part)
        part.update()
        return part
    start.made = made
    yield start
    for part in made:
        part.close()


def hear(ws, message_id=None):
    """(events, sound) until something is done."""
    if message_id:
        ws.send(json.dumps({"read": {"chat_id": "c1", "message_id": message_id}}))
    events, sound = [], b""
    while True:
        got = ws.recv(timeout=10)
        if isinstance(got, bytes):
            assert len(got) <= 9600
            sound += got
            continue
        events.append(json.loads(got))
        if {"done", "error", "end"} & set(events[-1]):
            return events, sound


LONG = ("This is the first sentence, and it is long enough to be a take of its own, "
        "because it goes on and on until nobody remembers how it began, which is fine.")


def test_an_answer_is_read_aloud_by_the_best_pc(hub, pc):
    low, best = pc("desktop", 1), pc("laptop", 3)
    until(lambda: hub.mouths() == ["laptop", "desktop"] and low.ready and best.ready)
    message = hub.answer(f"{LONG} And here is the second one, a bit wider.")
    with hub.device() as ws:
        events, sound = hear(ws, message)
        assert [e.get("say") for e in events if "say" in e] == [LONG, "And here is the second one, a bit wider."]
        assert [e["voice"] for e in events if "voice" in e] == [
            {"name": "laptop-voice", "node_id": "laptop", "rate": 24000, "pitch": 0.9, "effect": "none"}]  # Said once.
        first, second = (len(x).to_bytes(2, "little") for x in (LONG, "And here is the second one, a bit wider."))
        assert len(sound) > 40_000 and sound == first * (sound.count(first)) + second * 12000
        best.close()  # The laptop goes to sleep.
        until(lambda: hub.mouths() == ["desktop"])
        assert next(e["voice"]["name"] for e in hear(ws, message)[0] if "voice" in e) == "desktop-voice"


def test_a_failing_voice_is_replaced_and_a_missing_one_named(hub, pc):
    part = pc("laptop", 3)
    until(hub.mouths)
    with hub.device() as ws:
        assert "voice model failed (ValueError)" in hear(ws, hub.answer("Please fail at this sentence now."))[0][-1]["error"]
        assert hear(ws, hub.answer("It works again after that."))[1]
        assert "disconnected" in hear(ws, hub.answer("Now crash in the middle of it."))[0][-1]["error"]
        until(lambda: part.ready)  # Started again by itself.
        assert "not there" in hear(ws, 999)[0][-1]["error"]
        part.close()
        until(lambda: not hub.mouths())
        assert "no PC can speak" in hear(ws, hub.answer("Nobody is here to say it."))[0][-1]["error"]


def test_stop_ends_the_sound_at_once(hub, pc):
    pc("laptop", 3)
    until(hub.mouths)
    with hub.device() as ws:
        ws.send(json.dumps({"read": {"chat_id": "c1", "message_id": hub.answer("A very long sentence that goes on and on.")}}))
        while not isinstance(ws.recv(timeout=10), bytes):
            pass
        ws.send(json.dumps({"stop": True}))
        assert hear(ws)[0][-1] == {"done": "stopped"}
        events, sound = hear(ws, hub.answer("Something short instead."))
        assert events[-1] == {"done": "read"} and set(sound) == {24, 0}  # Nothing of the old sentence.


def test_only_known_pcs_and_fresh_tickets_get_in(hub, monkeypatch):
    for node, token in (("laptop", "desktop-token"), ("laptop", "test-worker"), ("laptop", "test-dashboard"), ("laptop", ""), ("..", "test-worker")):
        with pytest.raises(InvalidStatus):
            hub.link(node, token)
    with hub.link("old-pc", "test-worker") as ws:  # Never paired, so the shared token still speaks for it.
        ws.send(json.dumps({"part": "mouth", "model": "m", "voice": "v"}))
        until(hub.mouths)
        hub.http.post("/nodes/register", json={"node_id": "old-pc", "hardware": {}}, headers={"Authorization": "Bearer test-worker"})
        hub.http.post("/nodes/old-pc/withdraw").raise_for_status()
        with hub.device() as device:
            assert "no PC can speak" in hear(device, hub.answer("Is the PC that was shut out still used?"))[0][-1]["error"]
        assert hub.mouths() == []
    assert hub.http.post("/voice/ticket", headers={"Authorization": "Bearer test-worker"}).status_code == 403
    ticket = hub.http.post("/voice/ticket", json={}).json()["ticket"]
    for first, works in (({"ticket": ticket}, True), ({"ticket": ticket}, False), ({"ticket": None}, False), ([], False)):
        with connect(f"{hub.ws}/live", proxy=None) as ws:
            ws.send(json.dumps(first))
            if works:
                ws.send(json.dumps({"stop": True}))
                assert json.loads(ws.recv(timeout=5)) == {"done": "stopped"}
            else:
                with pytest.raises(ConnectionClosed):
                    ws.recv(timeout=5)
    monkeypatch.setattr(voice_relay, "TICKET_SECONDS", -1)
    assert not hub.app.state.voice.redeem(hub.app.state.voice.ticket())


def test_one_talk_at_a_time(hub):
    with hub.device() as first:
        first.send(json.dumps({"stop": True}))
        first.recv(timeout=5)
        with hub.device() as second:
            assert "Another device" in json.loads(first.recv(timeout=5))["end"]
            second.send(json.dumps({"stop": True}))
            assert json.loads(second.recv(timeout=5)) == {"done": "stopped"}


def test_the_dashboard_carries_the_connection(hub):
    """Browsers only ever talk to the dashboard. It checks who and from where, and passes nothing else on."""
    class Gate:
        origin = "https://a.ts.net"

        def user(self, headers):
            if headers.get("Tailscale-User-Login") != "me":
                raise PermissionError("no account")

    config = {"coordinator_url": str(hub.http.base_url), "auth_header": "Authorization", "auth_value": "Bearer test-dashboard"}
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), dashboard.build_handler(config, b"", {}, gate)) for gate in (None, Gate())]
    for one in servers:
        threading.Thread(target=one.serve_forever, daemon=True).start()
    local, signed = (f"ws://127.0.0.1:{one.server_port}/live" for one in servers)
    own = local.replace("ws:", "http:").removesuffix("/live")
    me = {"Tailscale-User-Login": "me"}
    for url, origin, headers, works in ((local, own, {}, True), (local, "https://evil.example", {}, False), (local, None, {}, False),
                                        (signed, Gate.origin, me, True), (signed, Gate.origin, {}, False), (signed, "https://evil.example", me, False)):
        if not works:
            with pytest.raises(InvalidHandshake):  # The refusal is plain HTTP/1.0.
                connect(url, origin=origin, additional_headers=headers, proxy=None).__enter__()
            continue
        with connect(url, origin=origin, additional_headers=headers, proxy=None) as ws:
            ws.send(json.dumps({"ticket": hub.app.state.voice.ticket()}))
            ws.send(json.dumps({"stop": True}))
            assert json.loads(ws.recv(timeout=5)) == {"done": "stopped"}
        until(lambda: hub.app.state.voice.talk is None)  # Closing the page ends it on the other side.
    for one in servers:
        one.shutdown()
        one.server_close()


def test_a_refused_pc_does_not_keep_trying(hub, pc):
    part = pc("laptop", 3, token="wrong")
    until(lambda: "does not accept" in part.text)
    assert not part.ready


def test_what_is_said_aloud():
    say = speech_text.sentences
    assert say("**Yes.** Your run `2c99156ab` in [practice](http://x/y) is done. See docs/voice.md for more.") == [
        "Yes. Your run in practice is done. See voice.md for more."]
    assert say("Look:\n```py\nprint('x')\n```\nThat is all there is to it.") == ["Look: The code is on the screen. That is all there is to it."]
    listed = say("These are the runs:\n" + "\n".join(f"- the run with number {i}" for i in range(9)))
    assert listed[-1].endswith("And 5 more, on the screen.") and "number 4" not in " ".join(listed)
    assert max(map(len, say("word, " * 200))) <= speech_text.MAX_SENTENCE and say("x " * 5000)[-1] == speech_text.REST
    assert say("You have two repos:\n- **practice** (branch `main`, on `pc-worker-1`)\n- **shop** (branch `main`)") == [
        "You have two repos: practice, branch main, on pc-worker-1. shop, branch main."]  # One take, one mood.
    assert say("It calls add(a, b) (the old one), really (yes).") == ["It calls add(a, b), the old one, really, yes."]
    assert say("Version 3.5 costs 2.50 now, he said.") == ["Version 3.5 costs 2.50 now, he said."] and say(" \n---\n") == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_under_node():
    script = """
const [S, V, W] = process.argv.slice(1).map((p) => require(p)), assert = require("assert");
const read = S.reader();
assert.deepStrictEqual([...read(new Uint8Array([0]))], []);
assert.deepStrictEqual([...read(new Uint8Array([64, 0, 192]))], [0.5, -0.5]);
assert(S.loudness(new Float32Array(100)) === 0 && S.loudness(new Float32Array(100).fill(0.3)) === 1);
assert.strictEqual(V.liveUrl({ protocol: "https:", host: "a.ts.net" }), "wss://a.ts.net/live");
assert.strictEqual(V.liveUrl({ protocol: "http:", host: "localhost:8080" }), "ws://localhost:8080/live");
const chat = (status) => ({ messages: [{ role: "assistant", status, message_id: 7 }] });
assert.deepStrictEqual([V.fresh(7, chat("done")), V.fresh(null, chat("done")), V.fresh(7, chat("failed")), V.fresh(7, null)], [7, null, null, null]);
const s = (speech, paired = true) => W.stateText({ choices: { paired }, speech: { voices: [{ name: "b", ready: true }], voice: "b", text: "", ...speech } });
assert.deepStrictEqual([s({ ready: true }), s({ voice: "" }), s({}), s({ text: "Loading" }), s({}, false)],
  ["Ready to speak.", "Off.", "Starting.", "Loading", "Starts once this PC is connected (step 3)."]);
"""
    done = subprocess.run(["node", "-e", script, *(str(ROOT / p) for p in ("dashboard/live-sound.js", "dashboard/voice.js", "worker_app/voice.js"))],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    page = (ROOT / "worker_app/panel.html").read_text(encoding="utf-8")
    assert set(re.findall(r'\$\("(\w+)"\)', (ROOT / "worker_app/voice.js").read_text(encoding="utf-8"))) <= set(re.findall(r'id="(\w+)"', page))


def test_the_parts_stay_apart():
    """The voice program gets no token, and torch never comes near the coordinator or the worker."""
    for folder in ("coordinator", "worker_node", "worker_app", "dashboard"):
        for path in (ROOT / folder).rglob("*.py"):
            assert not re.search(r"^\s*(import|from) (torch|voice_lab)\b", path.read_text(encoding="utf-8"), re.M), path
    assert "token" not in (ROOT / "voice_lab/mouth.py").read_text(encoding="utf-8").split('"""', 2)[2]
