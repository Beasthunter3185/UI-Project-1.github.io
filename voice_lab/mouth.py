"""python -m voice_lab.mouth --model qwen --voice butler: speaks for the worker app. Not meant to be started by hand.

Gets one sentence at a time through its input and answers with sound (worker_app/pipes.py). It has no network
connection to the coordinator, no token, and writes down nothing it says.
"""

import argparse
import queue
import sys
import threading

from worker_app import pipes

from .store import Store, Tuning, default_root

RANKS = {"pocket": 1, "qwen-small": 2, "qwen": 3}
PIECE = 9600  # Bytes: 0.2 seconds at 24 kHz.


def _source(voice) -> str:
    return f"saved:{voice.name}" if voice.source == "sample" else voice.source


class Mouth:
    def __init__(self, engine, source: str, tuning: Tuning, channel):
        self.engine, self.source, self.tuning, self.channel = engine, source, tuning, channel
        self._jobs, self._stopped, self._all = queue.Queue(), set(), 0

    def listen(self) -> None:
        """In a thread of its own, so that a stop is seen in the middle of a sentence."""
        try:
            while True:
                message = self.channel.receive()
                if not isinstance(message, dict):
                    continue
                if message.get("stop") == "all":
                    self._all += 1
                elif "stop" in message:
                    self._stopped.add(message["stop"])
                elif isinstance(message.get("say"), str):
                    self._jobs.put((message["id"], message["say"], self._all))
        except (EOFError, OSError, ValueError):
            self._jobs.put(None)

    def _speak(self, number: int, text: str, turn: int) -> None:
        pieces = self.engine.speak(self.source, text, self.tuning)
        try:
            for sound in pieces:
                if number in self._stopped or turn != self._all:
                    return
                for part in pipes.numbered(number, sound, PIECE):
                    self.channel.send(part)
            self.channel.send({"id": number, "done": True})
        finally:
            pieces.close()

    def run(self) -> None:
        threading.Thread(target=self.listen, daemon=True).start()
        while (job := self._jobs.get()) is not None:
            number, _, turn = job
            try:
                if number not in self._stopped and turn == self._all:
                    self._speak(*job)
            except OSError:
                return  # The app is gone.
            except Exception as exc:  # Its text could repeat the sentence, so only the kind.
                print(f"speaking failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                self.channel.send({"id": number, "failed": f"the voice model failed ({type(exc).__name__})"})
            self._stopped.discard(number)


def load(model: str, store: Store):
    if model == "pocket":
        from .engine import Engine
        return Engine(store)
    from .qwen_engine import QwenEngine
    return QwenEngine(store, size="small" if model == "qwen-small" else "large")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab.mouth")
    parser.add_argument("--model", choices=tuple(RANKS), required=True)
    parser.add_argument("--voice", required=True)
    args = parser.parse_args()
    channel, store = pipes.Channel(), Store(default_root())
    voice = next((v for v in store.all() if v.name == args.voice), None)
    if voice is None:
        raise SystemExit(f"There is no saved voice called {args.voice}")
    try:
        engine = load(args.model, store)
    except ImportError as exc:
        raise SystemExit(f"The voice model is not installed ({exc.name}): see docs/voice.md") from None
    b"".join(engine.speak(_source(voice), "One moment.", voice.tuning))  # The first sentence is always slower.
    channel.send({"model": engine.name, "voice": voice.name, "rank": RANKS[args.model], "rate": engine.rate,
                  "pitch": voice.tuning.pitch, "effect": voice.tuning.effect})
    Mouth(engine, _source(voice), voice.tuning, channel).run()


if __name__ == "__main__":
    main()
