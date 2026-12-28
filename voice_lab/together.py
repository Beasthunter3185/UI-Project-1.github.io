"""python -m voice_lab.together gemma4:12b --voice butler: does the PC's coding model get slower while the voice is loaded or speaks?"""

import argparse
import json
import threading
import urllib.request

from .mouth import _source, load
from .speed import LINES, measure
from .store import Store, default_root

PROMPT = "Explain in about 250 words how a bicycle stays upright."


def ask(url: str, model: str) -> dict:
    """Tokens a second of one answer, and how much of the model lies on the graphics card."""
    body = json.dumps({"model": model, "prompt": PROMPT, "stream": False, "options": {"num_predict": 300, "temperature": 0}}).encode()
    with urllib.request.urlopen(urllib.request.Request(f"{url}/api/generate", body, {"Content-Type": "application/json"}), timeout=600) as reply:
        done = json.load(reply)
    with urllib.request.urlopen(f"{url}/api/ps", timeout=10) as reply:
        loaded = next((m for m in json.load(reply)["models"] if m["name"] == model), {})
    return {"speed": done["eval_count"] / max(done["eval_duration"] / 1e9, 1e-6), "on_card": loaded.get("size_vram", 0) / max(loaded.get("size", 0), 1)}


def verdict(alone: float, loaded: float, speaking: float, gap: float) -> str:
    if gap > 0.05:
        return "The voice stutters while the model works. Let reviews of this PC wait while you talk, or use the small voice."
    if loaded < alone * 0.6:
        return "The model is much slower while the voice is loaded: together they do not fit on the card. A smaller model or the small voice would help."
    if speaking < alone * 0.5:
        return "The model slows down while the voice speaks, and is normal otherwise. Fine for talking now and then."
    return "Both work well together."


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab.together")
    parser.add_argument("model", help="the Ollama model of this PC, such as gemma4:12b")
    parser.add_argument("--voice", default="butler")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    args = parser.parse_args()
    store = Store(default_root())
    voice = next((v for v in store.all() if v.name == args.voice), None)
    if voice is None:
        raise SystemExit(f"There is no saved voice called {args.voice}")

    def show(when: str, found: dict) -> float:
        print(f"{when}: {found['speed']:.1f} tokens a second, {found['on_card']:.0%} of the model on the card", flush=True)
        return found["speed"]

    ask(args.ollama, args.model)  # Loads it, so that loading is not measured.
    alone = show("Alone", ask(args.ollama, args.model))
    print("Loading the voice.", flush=True)
    engine = load({"pocket-tts": "pocket", "qwen3-tts-small": "qwen-small"}.get(voice.engine, "qwen"), store)
    b"".join(engine.speak(_source(voice), "One moment.", voice.tuning))
    loaded = show("With the voice loaded", ask(args.ollama, args.model))
    result: dict = {}
    asking = threading.Thread(target=lambda: result.update(ask(args.ollama, args.model)))
    asking.start()
    runs = []
    while asking.is_alive():
        runs.append(measure(engine.speak(_source(voice), LINES[len(runs) % len(LINES)], voice.tuning), engine.rate))
    if not result or not runs:
        raise SystemExit("Ollama gave no answer in the last test")
    speaking = show("While it speaks", result)
    gap = max(r["gap"] for r in runs)
    print(f"The voice meanwhile: {min(r['speed'] for r in runs):.1f} times faster than speaking, longest gap {gap:.2f} s")
    print(verdict(alone, loaded, speaking, gap))


if __name__ == "__main__":
    main()
