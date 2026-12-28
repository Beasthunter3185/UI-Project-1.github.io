"""python -m voice_lab.speed clip.wav "its exact words": can this PC speak live with the Qwen voice?"""

import argparse
import time
import wave
from pathlib import Path

from .store import Store, Tuning, default_root

LINES = ("Your tests pass. All five of them.",
         "The reviewer, however, has found a loose thread. I do not tolerate loose threads.",
         "Shall we correct it together, quietly and precisely? It will take only a moment of your time.")


def measure(pieces, rate: int, clock=time.perf_counter) -> dict:
    """gap: how long the sound would have stopped in the middle, because the next piece was not ready."""
    began, first, length, gap, sound = clock(), None, 0.0, 0.0, []
    for piece in pieces:
        now = clock()
        if first is None:
            first = now
        gap = max(gap, now - first - length)
        length += len(piece) / 2 / rate
        sound.append(piece)
    if first is None:
        raise RuntimeError("the model made no sound")
    return {"first": first - began, "length": length, "speed": length / max(clock() - began, 1e-6), "gap": gap, "sound": b"".join(sound)}


def verdict(runs: list[dict]) -> str:
    if max(r["gap"] for r in runs) > 0.05 or min(r["speed"] for r in runs) < 1.1:
        return "Too slow for live talking: the sound would stutter."
    if max(r["first"] for r in runs) > 1.0:
        return "Smooth, but slow to start."
    return "Fast enough for live talking."


def _memory() -> str:
    import torch
    free, total = torch.cuda.mem_get_info()
    return f"{(total - free) / 1e9:.1f} of {total / 1e9:.1f} GB in use by all programs"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab.speed", description="Measure the Qwen voice on this PC.")
    parser.add_argument("clip", type=Path)
    parser.add_argument("words", help="exactly what is said in the clip")
    parser.add_argument("--size", choices=("large", "small"), default="large")
    parser.add_argument("--out", type=Path, default=default_root().parent, help="folder for the spoken test")
    args = parser.parse_args()
    import torch

    from .qwen_engine import QwenEngine
    if not torch.cuda.is_available():
        raise SystemExit("PyTorch finds no NVIDIA card here. See 'The larger voice' in docs/voice.md.")
    print(f"Card: {torch.cuda.get_device_name(0)}\nMemory before: {_memory()}", flush=True)
    print("Loading. The first time, the model is downloaded (large: 4.5 GB), which can take a while.", flush=True)
    engine = QwenEngine(Store(default_root()), size=args.size)
    engine.learn(args.clip.read_bytes(), args.words)
    b"".join(engine.speak("sample", "One moment.", Tuning(temperature=0.9)))  # The first sentence is always slower.
    runs = []
    for line in LINES:
        runs.append(measure(engine.speak("sample", line, Tuning(temperature=0.9)), engine.rate))
        r = runs[-1]
        print(f"First sound {r['first']:.2f} s, {r['length']:.1f} s of speech, {r['speed']:.1f} times faster than speaking, longest gap {r['gap']:.2f} s", flush=True)
    print(f"Memory after ({args.size} model): {_memory()}\n{verdict(runs)}")
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"test-{args.size}.wav"
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(engine.rate)
        file.writeframes(b"".join(r["sound"] for r in runs))
    print(f"Listen to it: {path}")


if __name__ == "__main__":
    main()
