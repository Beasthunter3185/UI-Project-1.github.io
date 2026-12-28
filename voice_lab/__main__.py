"""python -m voice_lab [--model qwen]: opens the page. Ctrl+C ends it."""

import argparse
import webbrowser
from pathlib import Path

from .server import serve
from .store import Store, default_root


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab", description="Try and tune the assistant's voice on this PC.")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--language", default="english", help="english, french, german, spanish, italian, portuguese or dutch")
    parser.add_argument("--model", choices=("pocket", "qwen", "qwen-small"), default="pocket",
                        help="pocket runs on any PC; qwen acts better and needs an NVIDIA card")
    parser.add_argument("--voices", type=Path, default=default_root(), help="where saved voices are kept")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        print("Loading the voice model. The first time it is downloaded, which can take a few minutes.", flush=True)
        store = Store(args.voices)
        if args.model == "pocket":
            from .engine import Engine
            engine = Engine(store, args.language)
        else:
            from .qwen_engine import QwenEngine
            engine = QwenEngine(store, args.language, "small" if args.model == "qwen-small" else "large")
    except ImportError as exc:
        raise SystemExit(f"The voice model is not installed ({exc.name}): see docs/voice.md") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    server = serve(engine, store, args.port)
    address = f"http://127.0.0.1:{args.port}/"
    print(f"Voice lab: {address}  (Ctrl+C ends it)", flush=True)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
