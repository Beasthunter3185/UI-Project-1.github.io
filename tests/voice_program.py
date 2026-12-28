"""A stand-in for the mouth and the ears: the real pipes and loops, without a model."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice_lab.ears import Ears  # noqa: E402
from voice_lab.mouth import Mouth  # noqa: E402
from voice_lab.store import Tuning  # noqa: E402
from worker_app import pipes  # noqa: E402


class Engine:
    def speak(self, source, text, tuning):
        if "crash" in text:
            sys.exit("The card is gone")
        if "fail" in text:
            raise ValueError(text)
        for _ in range(500 if "long" in text else 2):
            yield len(text).to_bytes(2, "little") * 6000  # 12,000 bytes: more than one piece.


class Hearing:
    """Loud sound is speech; silence after it ends a sentence. The first number says which."""

    def detector(self):
        return self

    def __init__(self):
        self._loud, self._count, self._done = False, 0, []

    def accept_waveform(self, samples):
        loud = abs(float(samples[0])) > 0.01
        if loud:
            self._count += 1
        elif self._loud:
            self._done.append(self._count)
            self._count = 0
        self._loud = loud

    is_speech_detected = property(lambda self: lambda: self._loud)
    empty = property(lambda self: lambda: not self._done)
    front = property(lambda self: type("Segment", (), {"samples": [float(self._done[0])]}))

    def pop(self):
        self._done.pop(0)

    def words(self, samples):
        if samples[0] == 13:
            raise RuntimeError("unlucky")
        return f"{int(samples[0])} pieces"


channel = pipes.Channel()
if sys.argv[1] == "ears":
    channel.send({"model": "fake", "rank": int(sys.argv[2]), "rate": 16000})
    Ears(Hearing(), channel).run()
    sys.exit()
print("noise from a library")
channel.send({"model": "fake", "voice": sys.argv[1], "rank": int(sys.argv[2]), "rate": 24000, "pitch": 0.9, "effect": "none"})
Mouth(Engine(), "saved:x", Tuning(), channel).run()
