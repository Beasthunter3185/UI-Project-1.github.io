"""The phone app's parts that need no phone, compiled with a plain JDK: connection, talk, orb, sound."""
import asyncio
import json
import re
import shutil
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from http.server import ThreadingHTTPServer

import pytest
from test_live_talk import answer, live  # noqa: F401 (fixture)
from test_voice_relay import ROOT, hub, pc, until  # noqa: F401 (fixtures)

from coordinator import live_talk
from dashboard import server as dashboard

PHONE = ROOT / "apps" / "phone"
SOURCE = PHONE / "src" / "commandcenter" / "live"
PLAIN = ("WebSocket", "Json", "Talk", "Look", "Sound", "Address")
needs_java = pytest.mark.skipif(not shutil.which("javac"), reason="no JDK")


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    out = tmp_path_factory.mktemp("classes")
    subprocess.run(["javac", "-Xlint:all,-options", "-encoding", "UTF-8", "-d", str(out), *(str(SOURCE / f"{n}.java") for n in PLAIN),
                    str(ROOT / "tests/phone/Check.java")], check=True, timeout=60)

    def run(*args):
        return subprocess.Popen(["java", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", str(out), "commandcenter.live.Check", *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    return run


def result(process):
    out, err = process.communicate(timeout=60)
    assert process.returncode == 0, out + err
    return out.splitlines()


@needs_java
@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_orb_looks_as_in_the_browser(java):
    script = """
    const O = require("./dashboard/live-orb.js"), L = require("./dashboard/live.js"), f = (n) => n.toFixed(4);
    for (const s of ["starting", "listening", "thinking", "speaking", "card", "paused", "over"]) for (const level of [0, 0.5, 1]) for (const calm of [false, true]) {
      const o = O.look(s, level, 5, calm);
      console.log(`${s} ${level.toFixed(1)} ${calm} ${o.colour} ${f(o.size)} ${f(o.light)} ${typeof o.ring === "number" ? f(o.ring) : o.ring} ${f(O.follow(0.5, level, 0.02))}|${L.line(s, "", calm)}`);
    }"""
    page = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    app = result(java("look"))
    same = [line for line in page if not line.startswith("over")]  # After the end the app invites to tap; the page closes.
    assert app[:len(same)] == same
    assert app[42:48] == ["address https://coordinator.tail1.ts.net", "address https://a.ts.net:8443", *["address "] * 4]
    assert app[48] == '{a=[1.0, -25.0, true, null, {b=x"ü' and app[49] == "}], c={}}"
    assert app[50:] == ['{} {} "a\\"\\\\\\u000aü"']


@needs_java
def test_the_effects_change_the_right_tones(java):
    level = {(e, int(h)): (float(a), float(b)) for e, h, a, b in (line.split() for line in result(java("sound")))}
    assert all(level["none", h][0] == level["none", h][1] for h in (100, 1000, 8000))
    assert level["radio", 1000][1] > level["radio", 1000][0] - 0.05
    assert level["radio", 100][1] < 0.5 < level["radio", 100][0] and level["radio", 8000][1] < 0.6
    assert all(abs(level["robot", h][0] - level["robot", h][1]) < 0.15 for h in (1000, 8000))


@pytest.fixture
def front(hub):  # noqa: F811
    config = {"coordinator_url": str(hub.http.base_url), "auth_header": "Authorization", "auth_value": "Bearer test-dashboard"}
    server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.build_handler(config, b"", {}, None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@needs_java
def test_a_whole_talk_through_the_dashboard(hub, live, front, java):  # noqa: F811
    phone = java("talk", front, "3", "pause", "2", "end")
    answer(hub, 'He said "well done". It is finished.')
    with hub.app.state.db.transaction() as conn:
        chat = conn.execute("SELECT chat_id FROM assistant_messages LIMIT 1").fetchone()[0]
    until(lambda: len(hub.http.get(f"/assistant/chats/{chat}").json()["messages"]) == 4)
    answer(hub, "Again.")
    lines = result(phone)
    said = "3 pieces"
    assert any(line.startswith("voice 24000") for line in lines)
    assert f'speaking||true|{said}|He said "well done". It is finished.||false' in lines
    assert any(line.startswith("paused|call|false|") for line in lines)  # The microphone is off.
    assert any(line.startswith("speaking||true|2 pieces|Again.") for line in lines)
    assert lines[-1].startswith("over ") and lines[-1].endswith("played true microphone false")


@needs_java
def test_goodbye_and_a_wrong_address(hub, live, front, java, monkeypatch):  # noqa: F811
    wrong = java("talk", front + "0" if front.endswith("1") else front[:-1])
    monkeypatch.setattr(live_talk, "bye", lambda text: True)
    lines = result(java("talk", front, "1"))
    assert lines[-1].startswith("over goodbye") and lines[-1].endswith("microphone false")
    assert result(wrong)[-1].startswith("over unreachable")


@needs_java
def test_a_lost_connection_comes_back(hub, live, front, java):  # noqa: F811
    phone = java("talk", front, "lost", "end")
    until(lambda: hub.app.state.voice.talk and hub.app.state.voice.talk.live)
    time.sleep(0.8)
    loop = hub.app.state.voice.talk._ear.get_loop()
    asyncio.run_coroutine_threadsafe(hub.app.state.voice.talk.socket.close(), loop)
    lines = result(phone)
    states = [line.split("|")[0] for line in lines]
    assert states[-1].startswith("over ") and states.count("starting") >= 1 and states.index("listening") < states.index("starting") < states.index("listening", states.index("starting"))


def test_the_app_asks_for_little_and_never_talks_without_encryption():
    ns = "{http://schemas.android.com/apk/res/android}"
    root = ET.parse(PHONE / "AndroidManifest.xml").getroot()
    asked = {p.get(ns + "name").rsplit(".", 1)[1] for p in root.iter("uses-permission")}
    assert asked == {"INTERNET", "RECORD_AUDIO", "POST_NOTIFICATIONS", "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_MICROPHONE", "WAKE_LOCK"}
    app = root.find("application")
    assert app.get(ns + "usesCleartextTraffic") == "false" and app.get(ns + "allowBackup") == "false"
    assert [e.get(ns + "name") for e in app if e.get(ns + "exported") == "true"] == [".MainActivity"]
    source = "\n".join(p.read_text(encoding="utf-8") for p in SOURCE.glob("*.java"))
    assert not re.search(r"android\.util\.Log|System\.out|printStackTrace|TrustManager|FileOutputStream", source)
    assert not re.search(r"[\w-]+\.ts\.net(?!\")", source.replace("...ts.net", "").replace("name.tailnet.ts.net", ""))


def test_all_reasons_have_words():
    """What the coordinator or the app can give as a reason is explained on the screen."""
    source = (SOURCE / "Look.java").read_text(encoding="utf-8")
    for why in ("quiet", "long", "call", "headphones", "locked", "battery", "lost", "device"):
        assert f"case {json.dumps(why)}: return" in source
