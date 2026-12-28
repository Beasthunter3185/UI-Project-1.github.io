"""Worker.exe runs this. The first copy becomes the host; every later one only opens the panel.

--background: no window (start with Windows). --quit: stop the host. --remove: also forget
everything saved here (used by the uninstaller).
"""

import json
import logging
import os
import sys
import time

import httpx

from . import windows
from .settings import Store


def _call_host(store: Store, path: str, seconds: float) -> str | None:
    """Ask the running host. It may still be starting, so try for a while."""
    until = time.monotonic() + seconds
    while True:
        try:
            host = json.loads((store.folder / "host.json").read_text(encoding="utf-8"))
            reply = httpx.post(f"http://127.0.0.1:{host['port']}{path}", headers={"X-Secret": host["secret"]},
                               timeout=5, trust_env=False)
            if reply.status_code == 200:
                return reply.json()["url"]
        except (OSError, ValueError, KeyError, httpx.HTTPError):
            pass
        if time.monotonic() > until:
            return None
        time.sleep(0.3)


def _host(store: Store, background: bool) -> None:
    from .panel import Panel
    from .supervisor import Supervisor

    supervisor = Supervisor(store)
    panel = Panel(store, supervisor)
    file = store.folder / "host.json"
    file.write_text(json.dumps({"port": panel.port, "secret": panel.secret, "pid": os.getpid()}), encoding="utf-8")
    supervisor.update()
    panel.voice.start()
    if not background:
        windows.open_window(panel.link())
    try:
        panel.quitting.wait()
    finally:
        file.unlink(missing_ok=True)
        panel.voice.close()
        supervisor.close()


def _stop_host(store: Store) -> None:
    if _call_host(store, "/quit", 1):
        until = time.monotonic() + 30  # The worker hands its task back first.
        while (store.folder / "host.json").exists() and time.monotonic() < until:
            time.sleep(0.3)
        time.sleep(1)


def main(args: list[str]) -> int:
    store = Store()
    logging.basicConfig(filename=store.folder / "app.log", filemode="w", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if "--quit" in args or "--remove" in args:
        _stop_host(store)
        if "--remove" in args:
            windows.set_autostart(False)
            store.forget()
        return 0
    if windows.only_copy():
        _host(store, "--background" in args)
        return 0
    if "--background" in args:
        return 0
    url = _call_host(store, "/link", 8)
    if url is None:
        logging.error("the running copy did not answer")
        return 1
    windows.open_window(url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
