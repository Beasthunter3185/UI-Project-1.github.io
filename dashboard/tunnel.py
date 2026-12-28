"""Carries the voice's WebSocket (/live) between the browser and the coordinator, byte by byte.

Only this one path. The gate has checked the account before; the coordinator also wants the one-time ticket. The
dashboard's token is not sent.
"""

import socket
import ssl
import threading
from urllib.parse import urlsplit

PATH = "/live"
IDLE_SECONDS = 120  # The coordinator's own pings come every 20 seconds, so this long means dead.
_PASSED = ("Sec-WebSocket-Key", "Sec-WebSocket-Version", "Sec-WebSocket-Extensions", "Sec-WebSocket-Protocol")


def wanted(path: str, headers) -> bool:
    return path == PATH and (headers.get("Upgrade") or "").lower() == "websocket"


def _open(coordinator_url: str) -> tuple[socket.socket, str]:
    parts = urlsplit(coordinator_url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    made = socket.create_connection((parts.hostname, port), timeout=10)
    if parts.scheme == "https":
        made = ssl.create_default_context().wrap_socket(made, server_hostname=parts.hostname)
    return made, parts.netloc


def _copy(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    for one in (source, target):  # One side is gone, so the other's waiting read has to end too.
        try:
            one.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def carry(browser: socket.socket, headers, coordinator_url: str) -> None:
    """Returns when the connection has ended. OSError: the coordinator could not be reached."""
    other, host = _open(coordinator_url)
    with other:
        lines = [f"GET {PATH} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade"]
        lines += [f"{name}: {headers[name]}" for name in _PASSED if headers.get(name)]
        other.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        for one in (browser, other):
            one.settimeout(IDLE_SECONDS)
        back = threading.Thread(target=_copy, args=(other, browser), daemon=True)
        back.start()
        _copy(browser, other)
        back.join(5)
