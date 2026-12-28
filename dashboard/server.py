"""Local dashboard: serves index.html and a fixed set of scripts, and proxies /api/* to the coordinator.

The bearer token lives in dashboard_config.json (git-ignored) and is added here, so
the browser never sees it. With "signin" in that file, every request must also pass the gate in
signin.py.
"""

import json
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import tunnel
except ImportError:  # Loaded as a file of its own, as the tests do.
    from dashboard import tunnel

BASE_DIR = Path(__file__).resolve().parent
PROXIED_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
# The only extra files served: fixed names, never built from the request path.
ASSET_NAMES = ("dashboard.css", "icon.svg", "app.webmanifest", "core.js", "signin.js", "stage.js", "inspector.js", "stage-view.js", "models.js", "providers.js", "folders.js", "github.js", "tools.js", "model-check.js", "choices.js", "model-lists.js",
               "lists.js", "display-settings.js", "settings.js", "build.js", "removed-pcs.js", "pairing.js", "nodes.js", "parts.js", "timeline.js", "code-files.js", "save-code.js", "runs.js", "cleanup.js", "accept-review.js", "story.js", "briefing.js", "closing.js", "plan-card.js", "approvals.js",
               "plan-sources.js", "plan-parts.js", "plan-keep.js", "plan-versions.js", "plan-draft.js", "plan-steps.js", "plan-chat.js", "plan-library.js", "map-model.js",
               "map-physics.js", "map-light.js", "map-draw.js", "map-sheet.js", "map-view.js", "live-sound.js", "live-mic.js", "live-worklet.js", "live-orb.js", "voice.js", "permits.js", "assistant.js", "live.js", "shell.js")
KINDS = {".css": "text/css", ".js": "application/javascript", ".svg": "image/svg+xml",
         ".webmanifest": "application/manifest+json"}
MAX_BODY = 2 * 1024 * 1024
# Served from docs/orbital, their only copy, so the dashboard and the reference cannot drift.
ORBITAL_DIR = BASE_DIR.parent / "docs" / "orbital"
ORBITAL_NAMES = ("orbital-geometry.js", "orbital-render.js", "orbital-dust.js",
                 "orbital-chain.js", "orbital-motion.js", "orbital-orbit.js", "orbital-cloud.js")


def load_config(path: Path | None = None) -> dict:
    return json.loads((path or BASE_DIR / "dashboard_config.json").read_text(encoding="utf-8"))


def ollama_models(config: dict) -> list[str]:
    """Model names from the configured Ollama (GET /api/tags), or [] if unset/unreachable.

    Read-only, a fixed path, and the dashboard bearer token is never sent to it.
    """
    base = str(config.get("ollama_url") or "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        return []
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=3) as resp:
            found = json.loads(resp.read(1_000_000)).get("models", [])
        return [m["name"] for m in found if isinstance(m, dict)
                and isinstance(m.get("name"), str)][:100]
    except Exception:
        return []


def load_assets() -> dict[str, bytes]:
    paths = [BASE_DIR / name for name in ASSET_NAMES]
    paths += [ORBITAL_DIR / name for name in ORBITAL_NAMES]
    return {"/" + path.name: path.read_bytes() for path in paths}


def build_handler(config: dict, index_html: bytes, assets: dict[str, bytes] | None = None, gate=None):
    class ProxyHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, content_type: str = "application/json", cookie: str | None = None):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")  # No clicks through a frame.
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, code: int, message: str):
            self._send(code, json.dumps({"detail": message}).encode("utf-8"))

        def _body(self) -> bytes | None:
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length > 0 else None

        def _gated(self, method: str):
            """Sign-in is on: who is it, and may they do this?"""
            try:
                gate.user(self.headers)
                if self.path == "/signin" or self.path.startswith("/signin/"):
                    reply, cookie = gate.handle(method, self.path, self.headers, self._body())
                    self._send(200, json.dumps(reply).encode("utf-8"), cookie=cookie)
                elif method == "GET":
                    self._route(method)
                elif self.path.startswith("/api/"):
                    self._proxy(method, gate.check_change(method, self.path[len("/api"):], self.headers, self._body()))
                else:
                    self._refuse(404, "not found")
            except Exception as exc:
                # A Refused carries its own code; anything else is a fault, and never lets it pass.
                self._refuse(getattr(exc, "code", 500), str(exc) if hasattr(exc, "code") else type(exc).__name__)

        def _proxy(self, method: str, data: bytes | None):
            url = config["coordinator_url"].rstrip("/") + self.path[len("/api"):]
            headers = {config["auth_header"]: config["auth_value"]}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    self._send(resp.status, resp.read(),
                               resp.headers.get("Content-Type", "application/json"))
            except urllib.error.HTTPError as e:
                self._send(e.code, e.read(), e.headers.get("Content-Type", "application/json"))
            except Exception as e:
                # The message names the failure only; headers are never included.
                self._send(502, json.dumps({"error": type(e).__name__}).encode("utf-8"))

        def _route(self, method: str):
            if method == "GET" and (self.path == "/" or self.path.startswith("/?")):
                self._send(200, index_html, "text/html; charset=utf-8")
            elif method == "GET" and assets and self.path in assets:  # Exact match only.
                self._send(200, assets[self.path], f"{KINDS[Path(self.path).suffix]}; charset=utf-8")
            elif method == "GET" and self.path == "/signin":
                self._send(200, b'{"mode": "local"}')
            elif method == "GET" and self.path == "/config/poll":
                self._send(200, json.dumps(
                    {"poll_interval_ms": config.get("poll_interval_ms", 4000)}).encode("utf-8"))
            elif method == "GET" and self.path == "/ollama/tags":
                self._send(200, json.dumps({"models": ollama_models(config)}).encode("utf-8"))
            elif self.path.startswith("/api/"):
                self._proxy(method, self._body())
            else:
                self._send(404, b'{"error":"not found"}')

        def handle_any(self, method: str):
            if int(self.headers.get("Content-Length") or 0) > MAX_BODY:
                self.close_connection = True
                return self._refuse(413, "too large")
            if method == "GET" and tunnel.wanted(self.path, self.headers):
                return self._live()
            return self._gated(method) if gate else self._route(method)

        def _live(self):
            """The voice's connection. Another website must not open it, so the page's own address is checked."""
            self.close_connection = True
            origin = gate.origin if gate else f"http://{self.headers.get('Host')}"
            try:
                if gate:
                    gate.user(self.headers)
                if self.headers.get("Origin") != origin:
                    return self._refuse(403, "The voice works only from the dashboard's own page.")
                tunnel.carry(self.connection, self.headers, config["coordinator_url"])
            except OSError as exc:
                self._refuse(502, type(exc).__name__)
            except Exception as exc:
                self._refuse(getattr(exc, "code", 500), str(exc) if hasattr(exc, "code") else type(exc).__name__)

        def log_message(self, format, *args):
            print(f"[dashboard] {format % args}")

    for name in PROXIED_METHODS:
        setattr(ProxyHandler, f"do_{name}", lambda self, name=name: self.handle_any(name))
    return ProxyHandler


if __name__ == "__main__":
    CONFIG = load_config()
    host = CONFIG.get("listen_host", "127.0.0.1")
    port = int(CONFIG.get("listen_port", 8080))
    GATE = None
    if CONFIG.get("signin"):  # Imported only then: the local page needs no extra package.
        import signin
        GATE = signin.from_config(CONFIG, BASE_DIR)
        print(f"Sign-in is on. Open {GATE.origin}")
    print(f"Dashboard listening on http://{host}:{port} -> {CONFIG['coordinator_url']}")
    html = (BASE_DIR / "index.html").read_bytes()
    # Threaded: browsers hold spare connections open, which would stall a single thread.
    ThreadingHTTPServer((host, port), build_handler(CONFIG, html, load_assets(), GATE)).serve_forever()
