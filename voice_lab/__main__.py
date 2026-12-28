"""python -m voice_lab: opens the page. Ctrl+C ends it."""

import argparse
import webbrowser
from pathlib import Path

from .server import serve
from .store import Store, default_root


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m voice_lab", description="Try and tune the assistant's voice on this PC.")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--language", default="english", help="english, french, german, spanish, italian, portuguese or dutch")
    parser.add_argument("--voices", type=Path, default=default_root(), help="where saved voices are kept")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        from .engine import Engine
        print("Loading the voice model. The first time it is downloaded, which can take a few minutes.", flush=True)
        store = Store(args.voices)
        engine = Engine(store, args.language)
    except ImportError:
        raise SystemExit("The voice model is not installed: pip install -r voice_lab/requirements.txt") from None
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
