"""The lab's page and its few calls. Answers only on this PC: 127.0.0.1, with Host and Origin checked, so that
no other website open in the browser can use the microphone sample or the model."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .store import Store, Tuning, new_voice

HERE = Path(__file__).resolve().parent
FILES = {"/": ("lab.html", "text/html"), "/lab.js": ("lab.js", "application/javascript"),
         "/sound.js": ("sound.js", "application/javascript")}
MAX_SAMPLE, MAX_JSON = 12_000_000, 20_000


def _voice_source(voice) -> str:
    return f"saved:{voice.name}" if voice.source == "sample" else voice.source


def build_handler(engine, store: Store, port: int):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes = b"", kind: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, value, code: int = 200):
            self._send(code, json.dumps(value).encode("utf-8"))

        def _allowed(self, change: bool) -> bool:
            if self.headers.get("Host") not in hosts:
                return False
            return not change or self.headers.get("Origin") in {f"http://{h}" for h in hosts}

        def _body(self, limit: int) -> bytes:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= limit:
                raise ValueError("this is empty or too large")
            return self.rfile.read(size)

        def do_GET(self):
            if not self._allowed(False):
                return self._json({"detail": "not allowed"}, 403)
            if self.path in FILES:
                name, kind = FILES[self.path]
                return self._send(200, (HERE / name).read_bytes(), kind)
            if self.path == "/voices":
                return self._json({"builtin": engine.builtin, "can_clone": engine.can_clone, "rate": engine.rate,
                                   "model": engine.name, "needs_text": engine.needs_text, "defaults": engine.defaults,
                                   "saved": [{**v.model_dump(), "id": _voice_source(v)} for v in store.all() if v.engine == engine.name]})
            self._json({"detail": "not found"}, 404)

        def do_POST(self):
            if not self._allowed(True):
                return self._json({"detail": "not allowed"}, 403)
            try:
                if self.path == "/sample":
                    if not engine.can_clone:
                        raise ValueError("this needs the larger model: see 'Your own voice' in docs/voice.md")
                    engine.learn(self._body(MAX_SAMPLE), unquote(self.headers.get("X-Sample-Text") or ""))
                    return self._json({})
                body = json.loads(self._body(MAX_JSON))
                if self.path == "/speak":
                    return self._speak(body)
                if self.path == "/save":
                    voice = new_voice(body["name"], body["source"], Tuning(**body["tuning"]), body.get("allowed") is True, engine.name)
                    if voice.source != "sample" and voice.source not in engine.builtin:
                        raise ValueError("choose a built-in voice or a new sample to save")
                    store.save(voice, engine.export if voice.source == "sample" else None)
                    return self._json({})
                if self.path == "/remove":
                    store.remove(body["name"])
                    engine.forget(body["name"])
                    return self._json({})
                self._json({"detail": "not found"}, 404)
            except (ValueError, KeyError, TypeError) as exc:
                self._json({"detail": str(exc)[:300]}, 422)
            except Exception as exc:  # Such as a voice that could not be downloaded. Details are in the black window.
                print(f"Failed: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
                self._json({"detail": f"This did not work ({type(exc).__name__}). A built-in voice is downloaded the first time it is used: is this PC online? The black window says more."}, 500)

        def _speak(self, body: dict):
            text = str(body["text"]).strip()
            if not text:
                raise ValueError("write something to say first")
            pieces = engine.speak(body["source"], text, Tuning(**body["tuning"]))
            first = next(pieces, b"")  # So that a wrong voice is still an error, not a cut-off sound.
            self.send_response(200)  # HTTP/1.0: the end of the connection is the end of the sound.
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(first)
                for piece in pieces:
                    self.wfile.write(piece)
            except OSError:
                pass  # Stop was pressed.
            finally:
                pieces.close()

        def log_message(self, format, *args):
            pass

    return Handler


def serve(engine, store: Store, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    server.RequestHandlerClass = build_handler(engine, store, server.server_address[1])
    return server
