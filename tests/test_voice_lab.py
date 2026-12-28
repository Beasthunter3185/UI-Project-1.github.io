"""The voice lab, with a stand-in for the voice model."""
import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from voice_lab.qwen_engine import QwenEngine
from voice_lab.server import serve
from voice_lab.speed import measure, verdict
from voice_lab.store import Store, Tuning

ROOT = Path(__file__).resolve().parent.parent
TUNING = {"temperature": 0.3, "steps": 1, "pitch": 1.0, "effect": "none"}


class Fake:
    name, builtin, rate, can_clone, sample = "fake", ["alba", "marius"], 24000, True, None
    needs_text, defaults, words = False, {"temperature": 0.3, "steps": 1}, None

    def learn(self, wav, text=""):
        self.sample, self.words = wav, text

    def speak(self, source, text, tuning):
        if source == "marius":
            raise ConnectionError("no network")
        if source != "alba" and not source.startswith("saved:"):
            raise ValueError("there is no such voice")
        yield b"\1\0" * 10
        yield b"\2\0" * 10

    def export(self, path):
        path.write_bytes(self.sample)

    def forget(self, name):
        pass


@pytest.fixture
def lab(tmp_path):
    engine = Fake()
    server = serve(engine, Store(tmp_path / "voices"), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None, origin=base, host=None, **headers):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = urllib.request.Request(base + path, data=data, headers={"Origin": origin, **({"Host": host} if host else {}), **headers})
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
    yield call, engine, tmp_path / "voices"
    server.shutdown()
    server.server_close()


def test_it_speaks_and_says_what_is_wrong(lab):
    call, _, _ = lab
    said = {"source": "alba", "text": "Hello", "tuning": TUNING}
    assert call("/speak", said) == (200, b"\1\0" * 10 + b"\2\0" * 10)
    for change, words in (({"text": " "}, b"write something"), ({"source": "nobody"}, b"no such voice"),
                          ({"tuning": {**TUNING, "temperature": 9}}, b"temperature")):
        code, body = call("/speak", {**said, **change})
        assert code == 422 and words in body


def test_a_failed_download_is_explained(lab):
    code, body = lab[0]("/speak", {"source": "marius", "text": "Hello", "tuning": TUNING})
    assert code == 500 and b"is this PC online" in body


def test_only_this_pc_and_this_page(lab):
    call, _, _ = lab
    assert call("/voices")[0] == 200 and call("/voices", host="evil.example")[0] == 403
    assert call("/sample", b"RIFF", origin="https://evil.example")[0] == 403
    assert call("/../server.py")[0] == 404


def test_a_sample_needs_permission_and_the_recording_is_not_kept(lab):
    call, engine, folder = lab
    assert call("/sample", b"RIFFsound")[0] == 200
    wanted = {"name": "mine", "source": "sample", "tuning": TUNING}
    code, body = call("/save", wanted)
    assert code == 422 and b"you may use it" in body and not folder.exists()
    assert call("/save", {**wanted, "allowed": True})[0] == 200
    saved = json.loads(call("/voices")[1])["saved"]
    assert [v["id"] for v in saved] == ["saved:mine"] and call("/save", {**wanted, "allowed": True})[0] == 422
    assert sorted(p.name for p in (folder / "mine").iterdir()) == ["voice.json", "voice.safetensors"]
    for name in ("../x", "A B", ""):
        assert call("/save", {**wanted, "name": name, "allowed": True})[0] == 422 and call("/remove", {"name": name})[0] == 422
    assert call("/remove", {"name": "mine"})[0] == 200 and not (folder / "mine").exists()
    engine.can_clone = False
    assert b"docs/voice.md" in call("/sample", b"RIFF")[1]


def test_the_words_of_a_sample_arrive_and_other_models_voices_stay_hidden(lab):
    call, engine, _ = lab
    assert call("/sample", b"RIFF", **{"X-Sample-Text": "It%E2%80%99s%20fine%2C%20really."})[0] == 200
    assert engine.words == "It\u2019s fine, really."
    assert call("/save", {"name": "mine", "source": "sample", "tuning": TUNING, "allowed": True})[0] == 200
    engine.name = "other"
    assert json.loads(call("/voices")[1])["saved"] == []


def test_the_larger_voice_asks_for_a_sample_and_its_words(tmp_path):
    engine = QwenEngine(Store(tmp_path), size="small", load=lambda size: size)
    assert (engine.name, engine.model) == ("qwen3-tts-small", "small")
    with pytest.raises(ValueError, match="word for word"):
        engine.learn(b"RIFF", "  ")
    with pytest.raises(ValueError, match="sample first"):
        next(engine.speak("sample", "Hello", Tuning()))
    with pytest.raises(ValueError, match="no such voice"):
        next(engine.speak("alba", "Hello", Tuning()))


def test_the_speed_test_notices_a_stutter():
    def run(*waits):
        now = [0.0]

        def pieces():
            for wait in waits:
                now[0] += wait
                yield b"\0\0" * 12000  # Half a second.
        return measure(pieces(), 24000, clock=lambda: now[0])
    good, late, slow = run(0.4, 0.2, 0.2, 0.2), run(0.4, 0.2, 1.3, 0.1), run(1.5, 0.1, 0.1, 0.1, 0.1)
    assert good["first"] == 0.4 and good["length"] == 2.0 and good["gap"] == 0 and round(good["speed"], 2) == 2.0
    assert round(late["gap"], 2) == 0.5
    assert verdict([good]).startswith("Fast enough") and verdict([good, late]).startswith("Too slow")
    assert verdict([slow]).startswith("Smooth")


def test_the_sound_code():
    done = subprocess.run(["node", "-e", """
const assert = require("assert"), S = require("./voice_lab/sound.js"), read = S.reader();
assert.deepEqual([...read(new Uint8Array([0, 64, 0]))], [0.5]); assert.deepEqual([...read(new Uint8Array([192]))], [-0.5]);
const v = new DataView(S.wav(new Float32Array([0, 1, -2]), 24000));
assert.equal(v.byteLength, 50); assert.equal(v.getUint32(24, true), 24000); assert.equal(v.getInt16(46, true), 32767); assert.equal(v.getInt16(48, true), -32767);
const tone = (seconds, loud) => new Float32Array(seconds * 1000).map((_, i) => loud * Math.sin(i));
assert.match(S.sampleProblem(tone(2, 0.5), 1000), /short/); assert.match(S.sampleProblem(tone(10, 0.01), 1000), /silent/);
assert.match(S.sampleProblem(tone(10, 3), 1000), /loud/); assert.equal(S.sampleProblem(tone(10, 0.5), 1000), "");
"""], cwd=ROOT, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
