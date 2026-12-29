"""The control panel: a small local web page, for the owner of this Windows account only.

It listens on 127.0.0.1. A page needs the cookie that a one-time link sets, and only Worker.exe can
make such a link, with the secret in this account's own folder. Host and Origin are checked too, so
no website can reach it through the browser.
"""

import json
import secrets
import subprocess
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from worker_node.paths import repo_folders
from worker_node.profiler import _hardware

from . import VERSION, pairing, setup_steps, windows
from .app_setup import AppSetup
from .folder_setup import FolderSetup
from .project_setup import ProjectSetup
from .tool_setup import ToolSetup
from .voice_setup import VoiceSetup

PAGES = {"/": ("panel.html", "text/html"), "/panel.css": ("panel.css", "text/css"),
         "/panel.js": ("panel.js", "application/javascript"), "/tools.js": ("tools.js", "application/javascript"),
         "/apps.js": ("apps.js", "application/javascript"), "/folders.js": ("folders.js", "application/javascript"), "/projects.js": ("projects.js", "application/javascript"), "/voice.js": ("voice.js", "application/javascript")}
_FIELDS = {"node_id", "default_model", "context_tokens", "repos_root", "allow_checks", "hours",
           "pause_on_battery", "yield_gpu"}


class Panel:
    def __init__(self, store, supervisor):
        self.store, self.supervisor, self.work = store, supervisor, setup_steps.Work()
        self.tools = ToolSetup(store, lambda: supervisor.update(restart=True))
        self.voice = VoiceSetup(store, lambda: supervisor.update(restart=True))
        self.folders = FolderSetup(store, lambda: supervisor.update(restart=True))
        self.apps = AppSetup(store, lambda: supervisor.update(restart=True))
        self.projects = ProjectSetup(store, self.work, lambda: supervisor.update(restart=True))
        self.secret, self._cookie, self._links = secrets.token_urlsafe(32), secrets.token_urlsafe(32), {}
        self.hardware = _hardware().model_dump(mode="json")
        self.pairing, self._slow, self._slow_at, self._picking = "", {}, 0.0, threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.port, self.quitting = self.server.server_port, threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        threading.Thread(target=self._watch_pairing, daemon=True).start()

    # --- links and requests ---
    def link(self) -> str:
        now = time.monotonic()
        self._links = {k: t for k, t in self._links.items() if t > now}
        key = secrets.token_urlsafe(24)
        self._links[key] = now + 60
        return f"http://127.0.0.1:{self.port}/open?key={key}"

    def _allowed(self, headers) -> bool:
        try:
            held = SimpleCookie(headers.get("Cookie") or "").get("agent_worker")
        except CookieError:
            held = None
        return held is not None and secrets.compare_digest(held.value.encode(), self._cookie.encode())

    def _handler(panel):
        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, kind: str = "application/json", extra: dict | None = None):
                self.send_response(code)
                for name, value in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)),
                                    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
                                    **(extra or {})}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, value) -> None:
                self._send(code, json.dumps(value).encode())

            def do_GET(self):
                if self.headers.get("Host") != f"127.0.0.1:{panel.port}":
                    return self._json(403, {"detail": "wrong address"})
                path, _, query = self.path.partition("?")
                if path == "/open" and panel._links.pop(query.removeprefix("key="), 0) > time.monotonic():
                    return self._send(303, b"", extra={"Location": "/", "Set-Cookie":
                                      f"agent_worker={panel._cookie}; Path=/; HttpOnly; SameSite=Strict"})
                if not panel._allowed(self.headers):
                    return self._send(403, b"Open this window with Worker.exe.", "text/plain")
                if path == "/state":
                    return self._json(200, panel.state())
                if path not in PAGES:
                    return self._json(404, {"detail": "not found"})
                name, kind = PAGES[path]
                self._send(200, Path(__file__).with_name(name).read_bytes(), kind)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(length, 100_000))
                own = secrets.compare_digest((self.headers.get("X-Secret") or "").encode(), panel.secret.encode())
                if self.headers.get("Host") != f"127.0.0.1:{panel.port}":
                    return self._json(403, {"detail": "wrong address"})
                if own and self.path in ("/link", "/quit"):  # Worker.exe, started again.
                    if self.path == "/quit":
                        panel.quitting.set()
                    return self._json(200, {"url": panel.link()})
                if not panel._allowed(self.headers) or self.headers.get("Origin") != f"http://127.0.0.1:{panel.port}":
                    return self._json(403, {"detail": "Open this window with Worker.exe."})
                try:
                    action = panel.actions().get(self.path)
                    if action is None:
                        return self._json(404, {"detail": "not found"})
                    values = json.loads(body or b"{}")
                    if not isinstance(values, dict):
                        raise ValueError("unexpected request")
                    self._json(200, action(values) or panel.state())
                except (ValueError, OSError) as exc:
                    self._json(422, {"detail": str(exc)[:300]})
                except Exception as exc:
                    self._json(500, {"detail": type(exc).__name__})

            def log_message(self, *args):
                pass

        return Handler

    # --- what the page shows ---
    def _checks(self) -> dict:
        """Slower questions, asked at most every 5 seconds."""
        if time.monotonic() - self._slow_at > 5:
            status = pairing.tailscale()
            self._slow = {
                "programs": {p: setup_steps.installed(p) for p in setup_steps.PROGRAMS},
                "tailscale": status is not None and status.get("BackendState") == "Running",
                "models": setup_steps.models(self.store.choices.ollama_url)}
            self._slow_at = time.monotonic()
        return self._slow

    def state(self) -> dict:
        gpus = self.hardware["gpus"]
        best = max(gpus, key=lambda g: g["vram_mb"], default=None)
        choices = self.store.choices.model_dump(exclude={"request_id"})
        return {"version": VERSION, "choices": choices, "gpu": best, "hardware": self.hardware, **self._checks(),
                "suggested": setup_steps.suggested(best and best["vram_mb"]),
                "code": pairing.code(self.store), "pairing": self.pairing,
                "running": self.supervisor.running, "refused": self.supervisor.refused,
                "worker": self.supervisor.state, "work": {"text": self.work.text, "running": self.work.running},
                "autostart": windows.autostart(), "installed": windows.launcher() is not None,
                "tools": self.tools.state(), "speech": self.voice.state(), "folders": self.folders.state(), "apps": self.apps.state(), "projects": self.projects.state()}

    # --- what the page can do ---
    def actions(self) -> dict:
        return {"/find": lambda v: {"found": pairing.find()}, "/ask": self._ask, "/cancel": self._cancel,
                "/save": self._save, "/pause": self._pause, "/unpair": self._unpair,
                "/autostart": lambda v: windows.set_autostart(v.get("on") is True),
                "/install": lambda v: self.work.install(str(v.get("program"))),
                "/pull": lambda v: self.work.pull(self.store.choices.ollama_url, str(v.get("model"))),
                "/choose-folder": self._choose_folder, **self.tools.actions(), **self.voice.actions(), **self.folders.actions(), **self.apps.actions(), **self.projects.actions(),
                "/log": lambda v: {"lines": self.supervisor.log_tail()}}

    def _ask(self, values: dict) -> None:
        url = str(values.get("coordinator_url") or "").strip().rstrip("/")
        if "://" not in url:
            url = f"http://{url}" + ("" if ":" in url else f":{pairing.PORT}")
        self.store.save(coordinator_url=url, node_id=str(values.get("node_id") or "").strip())
        pairing.ask(self.store, self.hardware)
        self.pairing = "pending"
        self.supervisor.update()

    def _cancel(self, _values: dict) -> None:
        self.store.save(request_id="")
        self.pairing = ""

    def _save(self, values: dict) -> None:
        changes = {k: v for k, v in values.items() if k in _FIELDS - {"node_id"}}
        folder = str(changes.get("repos_root") or "").strip()
        if folder:
            path = Path(folder)
            if not path.is_absolute():
                raise ValueError("The repo folder must be a full path, such as C:\\agent-repos")
            path.mkdir(parents=True, exist_ok=True)
        self.store.save(**changes)
        self.supervisor.update(restart=True)

    def _choose_folder(self, values: dict) -> dict:
        """Only fills in the field; nothing is stored before Save."""
        if not self._picking.acquire(blocking=False):
            raise ValueError("The folder window is already open. Look behind your other windows.")
        try:
            chosen = windows.choose_folder(str(values.get("start") or ""))
        except subprocess.TimeoutExpired:
            chosen = ""
        finally:
            self._picking.release()
        return self._describe(Path(chosen)) if chosen else {"folder": ""}

    @staticmethod
    def _describe(folder: Path) -> dict:
        """The worker needs the folder that holds the repos, so a repo itself means its parent."""
        inside = (folder / ".git").exists() and folder.parent != folder
        folder = folder.parent if inside else folder
        return {"folder": str(folder), "inside": inside, "repos": repo_folders(folder)[:50]}

    def _pause(self, values: dict) -> None:
        self.store.save(paused=values.get("on") is True)
        self.supervisor.update()

    def _unpair(self, _values: dict) -> None:
        self.store.save(paired=False, request_id="")
        self.supervisor.update()
        self.voice.start()  # Its connection ends with the pairing.
        self.pairing = ""

    def _watch_pairing(self) -> None:
        while not self.quitting.wait(3):
            if self.store.choices.request_id:
                self.pairing = pairing.check(self.store)
                if self.pairing in ("approved", "rejected", "expired"):
                    if self.pairing != "approved":
                        self.store.save(request_id="")
                    self.supervisor.update(restart=True)
                    self.voice.start()
