"""Live mode from the coordinator's side: hears, asks, speaks, is interrupted, pauses and ends."""
import json
import re
import shutil
import subprocess
import time

import pytest
from test_voice_relay import ROOT, hub, pc, until  # noqa: F401 (fixtures)

from coordinator import live_talk

LOUD, QUIET = (8000).to_bytes(2, "little") * 512, b"\0\0" * 512


class Device:
    """Plays at once whatever it gets."""

    def __init__(self, hub, **live):
        self.hub, self.ws, self.sound, self.seen = hub, hub.device(), 0, []
        self.send(live={"chat_id": None, **live})

    def send(self, **message):
        self.ws.send(json.dumps(message))

    def say(self, pieces=3):
        for _ in range(pieces):
            self.ws.send(LOUD)
        self.ws.send(QUIET)

    def until(self, key, value=None, plays=True):
        while True:
            got = self.ws.recv(timeout=8)
            if isinstance(got, bytes):
                self.sound += len(got)
                continue
            got = json.loads(got)
            self.seen.append(got)
            if got.get("done") == "read" and plays:
                self.send(played=True)
            if key in got and value in (None, got[key]):
                return got

    def ready(self):
        self.until("ears", "laptop")
        until(lambda: self.hub.app.state.voice.talk._ears)
        return self


@pytest.fixture
def live(hub, pc, monkeypatch):  # noqa: F811
    monkeypatch.setattr("coordinator.assistant.require_model", lambda conn: None)
    monkeypatch.setattr("coordinator.assistant._claim", lambda conn: None)  # No model: the test answers.
    pc("laptop", 2, part="ears"), pc("laptop", 3)
    until(lambda: hub.http.get("/voice").json()["ears"] and hub.mouths())
    made = []

    def start(**more):
        made.append(Device(hub, **more).ready())
        return made[-1]
    yield start
    for one in made:
        one.ws.close()


def answer(hub, text="It is done.", **more):  # noqa: F811
    def write():
        values = {"status": "done", "content": text, **more}
        with hub.app.state.db.transaction() as conn:
            return conn.execute(f"UPDATE assistant_messages SET {', '.join(f'{k} = ?' for k in values)} WHERE status = 'pending'",
                                tuple(values.values())).rowcount
    until(write)


def chat(hub, device):  # noqa: F811
    found = next(m["chat_id"] for m in device.seen if "chat_id" in m)
    return hub.http.get(f"/assistant/chats/{found}").json()["messages"]


def test_a_spoken_question_is_answered_aloud_and_stands_in_a_chat(hub, live):  # noqa: F811
    device = live()
    device.say(3)
    device.until("you", "3 pieces")
    device.until("state", "thinking")
    answer(hub)
    assert device.until("answer")["answer"]["text"] == "It is done."
    device.until("state", "listening")
    assert device.sound > 0 and {"say": "It is done."} in device.seen
    assert [(m["role"], m["content"]) for m in chat(hub, device)] == [("user", "3 pieces"), ("assistant", "It is done.")]
    with hub.app.state.db.transaction() as conn:
        assert conn.execute("SELECT spoken FROM assistant_messages WHERE role = 'assistant'").fetchone()[0] == 1


def test_talking_interrupts_him(hub, live):  # noqa: F811
    device = live()
    device.say()
    answer(hub, "This is a long story. It goes on.")
    device.until("say")
    device.ws.send(LOUD)
    device.until("hush")
    device.until("state", "listening")
    device.ws.send(QUIET)
    device.until("you", "1 pieces")
    device.until("state", "thinking")
    assert {"say": "It goes on."} not in device.seen


def test_without_interrupting_only_a_tap_stops_him(hub, live):  # noqa: F811
    device = live(interrupt=False)
    device.say()
    answer(hub, "This is a long story.")
    device.until("say")
    device.say()
    device.send(stop=True)
    device.until("state", "listening")
    assert [m for m in device.seen if "you" in m] == [{"you": "3 pieces"}]


def test_what_you_add_while_he_thinks_is_asked_too(hub, live):  # noqa: F811
    device = live()
    device.say(3)
    device.until("chat_id")
    device.say(2)
    device.until("you", "2 pieces")
    answer(hub, "First.")
    device.until("chat_id")
    answer(hub, "Second.")
    assert device.until("answer")["answer"]["text"] == "Second."
    assert [m["content"] for m in chat(hub, device)] == ["3 pieces", "First.", "2 pieces", "Second."]


def test_a_card_waits_for_a_hand_and_words_never_press_it(hub, live):  # noqa: F811
    with hub.app.state.db.transaction() as conn:
        conn.execute("INSERT INTO nodes (node_id, hardware, last_seen, compute_enabled) VALUES ('p', '{}', ?, 1)", (time.time(),))
    device = live()
    device.say()
    answer(hub, "Shall I stop?", card=json.dumps({"command": "stop_pc_work", "fields": {}}))
    assert device.until("answer")["answer"]["card"] is True
    device.until("state", "card")
    assert {"say": live_talk.PHRASES["card"]} in device.seen
    device.say()  # "Yes" would be only another sentence.
    device.until("state", "thinking")
    assert chat(hub, device)[1]["card"]["pressed"] is False


def test_silence_pauses_and_a_tap_goes_on(hub, live, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live_talk, "QUIET_SECONDS", 0.3)
    device = live()
    assert device.until("state", "paused")["why"] == "quiet"
    device.say()  # Not heard.
    monkeypatch.setattr(live_talk, "QUIET_SECONDS", 60)
    device.send(resume=True)
    device.until("state", "listening")
    device.send(pause="call")
    assert device.until("state", "paused")["why"] == "call"
    assert not [m for m in device.seen if "you" in m]


def test_goodbye_and_no_model(hub, live, monkeypatch):  # noqa: F811
    def none(conn):
        raise live_talk.ProviderConflict("no model is set")
    monkeypatch.setattr("coordinator.assistant.require_model", none)
    device = live()
    device.say()
    assert device.until("error")["error"] == "no model is set"
    device.until("state", "listening")
    assert {"say": live_talk.PHRASES["failed"]} in device.seen
    monkeypatch.setattr(live_talk, "bye", lambda text: True)
    device.say()
    assert device.until("state", "over")["why"] == "goodbye" and {"say": "Goodbye."} in device.seen


def test_half_an_hour_and_a_slow_answer(hub, live, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live_talk, "MOMENT_SECONDS", 0.2)
    device = live()
    device.say()
    device.until("say", "One moment.")
    answer(hub)
    device.until("answer")
    monkeypatch.setattr(live_talk, "LONG_SECONDS", 0.1)
    assert device.until("state", "paused")["why"] == "long"


def test_another_pc_listens_or_the_talk_says_that_none_can(hub, pc, live, monkeypatch):  # noqa: F811
    monkeypatch.setattr("coordinator.voice_talk.EARS_SECONDS", 1)
    device = live()
    pc("desktop", 1, part="ears")
    until(lambda: len(hub.http.get("/voice").json()["ears"]) == 2)
    pc.made[0].close()
    device.until("ears", "desktop")
    pc.made[-1].close()
    assert "disconnected" in device.until("deaf")["deaf"]


@pytest.mark.parametrize("text, over", [("Goodbye.", True), ("Okay, stop listening.", True), ("Thank you, that is all.", True), ("Tschüss!", True),
                                        ("Why did it say goodbye?", False), ("Stop the run.", False), ("Bye the way, what is new?", False)])
def test_ending_words(text, over):
    assert live_talk.bye(text) is over


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_pages_pure_parts():
    script = """
    const a = require("assert"), O = require("./dashboard/live-orb.js"), W = require("./dashboard/live-worklet.js"), L = require("./dashboard/live.js");
    a(O.look("speaking", 1, 0, false).size > O.look("speaking", 0, 0, false).size);
    a.strictEqual(O.look("speaking", 1, 0, true).size, O.look("speaking", 0, 0, true).size);  // Calm: only brighter.
    a(O.look("speaking", 1, 0, true).light > O.look("speaking", 0, 0, true).light);
    a.strictEqual(O.look("paused", 1, 0, false).size, O.look("paused", 0, 0, false).size);
    a.strictEqual(O.look("card", 0, 9, false).ring, "whole"); a.strictEqual(O.look("listening", 0, 9, false).ring, null);
    a.notStrictEqual(O.look("thinking", 0, 1, false).ring, O.look("thinking", 0, 2, false).ring); a.strictEqual(O.look("thinking", 0, 1, true).ring, 0);
    a(Math.abs(O.follow(O.follow(0, 1, 0.01), 1, 0.01) - O.follow(0, 1, 0.02)) < 1e-9);
    for (const from of [48000, 44100, 16000]) {
      const out = [], give = (v) => out.push(v), go = W.resampler(from, 16000);
      for (let i = 0; i < from; i += 128) go(Array.from({ length: Math.min(128, from - i) }, (_, k) => Math.sin(2 * Math.PI * 440 * (i + k) / from)), give);
      a(Math.abs(out.length - 16000) <= 1, from + ": " + out.length);
      const turns = out.filter((v, i) => i && out[i - 1] < 0 && v >= 0).length;
      a(Math.abs(turns - 440) <= 2 && Math.max(...out) > 0.95, from + ": " + turns);
    }
    a.strictEqual(L.line("paused", "quiet", true), "Nobody spoke for a minute. Tap the orb to go on."); a(L.line("speaking", "", false).includes("Tap"));
    """
    done = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_the_orb_uses_the_dashboards_colours():
    css, orb = (ROOT / "dashboard" / "dashboard.css").read_text(), (ROOT / "dashboard" / "live-orb.js").read_text()
    for state, name in (("listening", "active"), ("speaking", "hub"), ("card", "blocked"), ("paused", "idle")):
        colour = re.search(rf"--{name}:(#\w+)", css)[1]
        assert f'{state}: "{colour}"' in orb


def test_the_voice_programs_stay_out_of_the_rest():
    for path in [*(ROOT / "coordinator").rglob("*.py"), *(ROOT / "worker_node").rglob("*.py"), *(ROOT / "worker_app").rglob("*.py"), *(ROOT / "dashboard").glob("*.py")]:
        assert not re.search(r"^\s*(import|from) (torch|sherpa_onnx|voice_lab)", path.read_text(encoding="utf-8"), re.M), path


def test_a_pause_outlives_a_lost_connection(live):
    device = live(paused="call")
    device.say()
    device.send(resume=True)
    device.until("state", "listening")
    assert [m["state"] for m in device.seen if "state" in m] == ["paused", "listening"] and not [m for m in device.seen if "you" in m]


def test_a_pause_while_he_thinks_is_not_ended_by_the_answer(hub, live):  # noqa: F811
    device = live()
    device.say()
    device.until("state", "thinking")
    device.send(pause="tap")
    device.until("state", "paused")
    answer(hub, "Ready.")
    time.sleep(1)
    device.send(resume=True)
    assert device.until("answer")["answer"]["text"] == "Ready."
    states = [m["state"] for m in device.seen if "state" in m]
    assert states[-4:] == ["thinking", "paused", "thinking", "speaking"]


def test_a_question_for_permission_is_said_and_words_do_not_answer_it(hub, live, monkeypatch):  # noqa: F811
    asked = {"now": True}
    real = live_talk.assistant_chats.detail

    def detail(conn, chat_id):
        found = real(conn, chat_id)
        found.messages[-1].permission = asked["now"] and found.messages[-1].status == "pending"
        return found
    monkeypatch.setattr(live_talk.assistant_chats, "detail", detail)
    device = live()
    device.say(3)
    device.until("state", "card")
    device.until("say", live_talk.PHRASES["card"])
    device.say(2)  # "Yes!" is only one more sentence, asked after the answer.
    device.until("you", "2 pieces")
    asked["now"] = False
    device.until("state", "thinking")
    answer(hub, "Done.")
    device.until("chat_id")
    answer(hub, "Yes what?")
    assert device.until("answer")["answer"]["text"] == "Yes what?"
