"""python -m voice_lab.ears: turns speech into words for the worker app. Not meant to be started by hand.

Gets 16 kHz sound through its input (worker_app/pipes.py) and answers when somebody starts to speak, stops, and what was
said. Parakeet (NVIDIA, CC-BY-4.0) does the words and Silero (MIT) finds the speech, both on the processor. Nothing is
stored or written down.
"""

import argparse
import os
import queue
import sys
import threading
from array import array

from worker_app import pipes

RATE, WINDOW = 16_000, 512  # Silero looks at 512 numbers at a time.
SILENCE, SHORTEST, LONGEST = 0.6, 0.25, 30.0  # Seconds.
BEHIND = 50  # Pieces waiting, about 5 seconds: older ones are dropped rather than answered late.
WORDS = ("csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", "1b9656b62082e659d631466eedad15e7fa75b2e0")
SPEECH = ("csukuangfj/vad", "fba88cd2e921609e7675c3aaf51e0b9b295da4bc")


class Parakeet:
    name = "parakeet-v3"

    def __init__(self, threads: int):
        import sherpa_onnx
        from huggingface_hub import hf_hub_download

        def get(name: str, source=WORDS) -> str:
            return hf_hub_download(source[0], name, revision=source[1])
        self._words = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=get("encoder.int8.onnx"), decoder=get("decoder.int8.onnx"), joiner=get("joiner.int8.onnx"),
            tokens=get("tokens.txt"), num_threads=threads, model_type="nemo_transducer")
        self._config = sherpa_onnx.VadModelConfig()
        silero = self._config.silero_vad
        silero.model, silero.threshold = get("silero_vad.onnx", SPEECH), 0.5
        silero.min_silence_duration, silero.min_speech_duration, silero.max_speech_duration = SILENCE, SHORTEST, LONGEST
        self._config.sample_rate, self._config.num_threads = RATE, 1
        self._detector = sherpa_onnx.VoiceActivityDetector

    def detector(self):
        return self._detector(self._config, buffer_size_in_seconds=60)

    def words(self, samples) -> str:
        stream = self._words.create_stream()
        stream.accept_waveform(RATE, samples)
        self._words.decode_stream(stream)
        return stream.result.text.strip()


class Listening:
    """One device's sound, until it stops. tell(message) sends what was noticed."""

    def __init__(self, engine, tell):
        self._engine, self._detector, self._tell = engine, engine.detector(), tell
        self._rest, self._speaking = b"", False

    def take(self, sound: bytes) -> None:
        self._rest += sound
        whole = len(self._rest) // (WINDOW * 2) * WINDOW * 2
        samples = [n / 32768 for n in array("h", self._rest[:whole])]
        self._rest = self._rest[whole:]
        for at in range(0, len(samples), WINDOW):
            self._detector.accept_waveform(samples[at:at + WINDOW])
            if (now := self._detector.is_speech_detected()) != self._speaking:
                self._speaking = now
                self._tell({"speech": now})
            while not self._detector.empty():
                said = self._engine.words(list(self._detector.front.samples))
                self._detector.pop()
                if said:
                    self._tell({"heard": said[:2000]})


class Ears:
    def __init__(self, engine, channel):
        self.engine, self.channel, self._todo = engine, channel, queue.Queue()

    def listen(self) -> None:
        try:
            while True:
                message = self.channel.receive()
                if isinstance(message, bytes):
                    if self._todo.qsize() < BEHIND:
                        self._todo.put((int.from_bytes(message[:4], "big"), message[4:]))
                elif message.get("stop") == "all":
                    self._todo.put(("all", None))
                elif "stop" in message:
                    self._todo.put((message["stop"], None))
                elif "listen" in message:
                    self._todo.put((message["listen"], "new"))
        except (EOFError, OSError, ValueError):
            self._todo.put(None)

    def run(self) -> None:
        threading.Thread(target=self.listen, daemon=True).start()
        open_ones: dict[int, Listening] = {}
        while (item := self._todo.get()) is not None:
            number, what = item
            try:
                if number == "all":
                    open_ones.clear()
                elif what == "new":
                    open_ones[number] = Listening(self.engine, lambda m, n=number: self.channel.send({"id": n, **m}))
                elif what is None:
                    open_ones.pop(number, None)
                elif number in open_ones:
                    open_ones[number].take(what)
            except OSError:
                return  # The app is gone.
            except Exception as exc:
                print(f"listening failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                open_ones.pop(number, None)
                self.channel.send({"id": number, "failed": f"the speech model failed ({type(exc).__name__})"})


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab.ears")
    parser.add_argument("--threads", type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()
    channel = pipes.Channel()
    try:
        engine = Parakeet(args.threads)
    except ImportError as exc:
        raise SystemExit(f"The speech model is not installed ({exc.name}): see docs/voice.md") from None
    channel.send({"model": engine.name, "rank": 2, "rate": RATE})
    Ears(engine, channel).run()


if __name__ == "__main__":
    main()
