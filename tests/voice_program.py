"""A stand-in for the mouth and the ears: the real pipes and loops, without a model."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


channel = pipes.Channel()
print("noise from a library")
channel.send({"model": "fake", "voice": sys.argv[1], "rank": int(sys.argv[2]), "rate": 24000, "pitch": 0.9, "effect": "none"})
Mouth(Engine(), "saved:x", Tuning(), channel).run()
