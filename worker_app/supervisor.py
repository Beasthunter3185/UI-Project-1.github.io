"""Keeps the worker process running while it should be, and knows its last reported state."""

import json
import logging
import logging.handlers
import subprocess
import sys
import threading
import time
from pathlib import Path

from .windows import NO_WINDOW

STOP_SECONDS = 25
log = logging.getLogger(__name__)


def _python() -> str:
    # python.exe, not pythonw.exe: its hidden console is shared by git and the checks, which
    # would otherwise each flash a window.
    return str(Path(sys.executable).with_name("python.exe"))


class Supervisor:
    def __init__(self, store, command: list[str] | None = None):
        self.store, self.command = store, command or [_python(), "-m", "worker_app.child"]
        self.state, self.refused, self._child = {}, False, None
        self._lock, self._wanted, self._changed = threading.RLock(), False, threading.Event()
        self._lines = logging.getLogger("worker_app.worker_log")
        self._lines.propagate = False
        self._lines.setLevel(logging.INFO)
        self._handler = logging.handlers.RotatingFileHandler(
            store.folder / "worker.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        self._lines.addHandler(self._handler)
        threading.Thread(target=self._loop, daemon=True).start()

    @property
    def running(self) -> bool:
        return self._child is not None and self._child.poll() is None

    def update(self, restart: bool = False) -> None:
        """Start or stop according to the saved choices; restart after a change to them."""
        with self._lock:
            c = self.store.choices
            self._wanted = bool(c.paired and not c.paused and c.default_model)
            if restart:
                self.refused = False
            if not self._wanted or restart:
                self._stop()
        self._changed.set()

    def close(self) -> None:
        with self._lock:
            self._wanted = False
            self._stop()
        self._lines.removeHandler(self._handler)
        self._handler.close()

    def _stop(self) -> None:
        child, self._child, self.state = self._child, None, {}
        if child is None or child.poll() is not None:
            return
        try:
            child.stdin.close()  # The worker hands its task back, then ends.
            child.wait(STOP_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            child.kill()

    def _start(self) -> None:
        self._child = child = subprocess.Popen(
            self.command, env=self.store.environment(), cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        threading.Thread(target=self._read_state, args=(child,), daemon=True).start()
        threading.Thread(target=self._read_log, args=(child,), daemon=True).start()

    def _read_state(self, child) -> None:
        for line in child.stdout:
            try:
                if child is self._child:
                    self.state = json.loads(line)
            except ValueError:
                continue

    def _read_log(self, child) -> None:
        for line in child.stderr:
            self._lines.info(line.decode("utf-8", errors="replace").rstrip()[:2000])

    def _loop(self) -> None:
        delay = 2.0
        while True:
            self._changed.wait(delay)
            self._changed.clear()
            with self._lock:
                child = self._child
                if child is not None and child.poll() is not None:
                    self._child, self.state = None, {}
                    self.refused = child.returncode == 3
                    delay = min(delay * 2, 60)  # Not in a tight circle if it keeps failing.
                    log.warning("worker ended with code %s", child.returncode)
                    continue
                if child is not None and time.monotonic() - self._started > 120:
                    delay = 2.0
                if self._wanted and child is None and not self.refused:
                    self._started = time.monotonic()
                    try:
                        self._start()
                    except OSError as exc:
                        log.error("worker could not start: %s", exc)
                        delay = min(delay * 2, 60)

    def log_tail(self, lines: int = 40) -> list[str]:
        try:
            text = (self.store.folder / "worker.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return text.splitlines()[-lines:]
