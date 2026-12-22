"""Local dashboard: serves index.html and a fixed set of scripts, and proxies /api/* to the coordinator.

The bearer token lives in dashboard_config.json (git-ignored) and is added here, so
the browser never sees it.
"""

import json
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROXIED_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
# The only extra files served: fixed names, never built from the request path.
ASSET_NAMES = ("dashboard.css", "core.js", "stage.js", "inspector.js", "stage-view.js", "models.js", "providers.js", "github.js", "presets.js", "hierarchy.js",
               "deploy.js", "nodes.js", "timeline.js", "runs.js", "cleanup.js", "plan-card.js", "approvals.js",
               "plan-models.js", "plan-sources.js", "plan-draft.js", "plan-chat.js", "shell.js")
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


def build_handler(config: dict, index_html: bytes, assets: dict[str, bytes] | None = None):
    class ProxyHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, content_type: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _proxy(self, method: str):
            url = config["coordinator_url"].rstrip("/") + self.path[len("/api"):]
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length) if length > 0 else None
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
                kind = "text/css" if self.path.endswith(".css") else "application/javascript"
                self._send(200, assets[self.path], f"{kind}; charset=utf-8")
            elif method == "GET" and self.path == "/config/poll":
                self._send(200, json.dumps(
                    {"poll_interval_ms": config.get("poll_interval_ms", 4000)}).encode("utf-8"))
            elif method == "GET" and self.path == "/ollama/tags":
                self._send(200, json.dumps({"models": ollama_models(config)}).encode("utf-8"))
            elif self.path.startswith("/api/"):
                self._proxy(method)
            else:
                self._send(404, b'{"error":"not found"}')

        def log_message(self, format, *args):
            print(f"[dashboard] {format % args}")

    for name in PROXIED_METHODS:
        setattr(ProxyHandler, f"do_{name}", lambda self, name=name: self._route(name))
    return ProxyHandler


if __name__ == "__main__":
    CONFIG = load_config()
    host = CONFIG.get("listen_host", "127.0.0.1")
    port = int(CONFIG.get("listen_port", 8080))
    print(f"Dashboard listening on http://{host}:{port} -> {CONFIG['coordinator_url']}")
    html = (BASE_DIR / "index.html").read_bytes()
    # Threaded: browsers hold spare connections open, which would stall a single thread.
    ThreadingHTTPServer((host, port), build_handler(CONFIG, html, load_assets())).serve_forever()
