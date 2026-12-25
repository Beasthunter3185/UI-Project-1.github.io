"""How fast each PC is writing right now. Held in memory only, and never any of the text."""

import threading
import time

from pydantic import BaseModel

KEEP_SECONDS = 6  # A PC reports every 2 s; three missed reports and it is no longer live.


class LiveRate(BaseModel):
    pieces: int  # Streamed chunks so far. Close to tokens, but not an exact count.
    pieces_per_sec: float


class LiveRates:
    def __init__(self):
        self._seen: dict[str, tuple[float, LiveRate]] = {}
        self._lock = threading.Lock()  # Routes run on several threads.

    def record(self, node_id: str, pieces: int, seconds: float) -> None:
        rate = LiveRate(pieces=pieces, pieces_per_sec=round(pieces / max(seconds, 0.1), 1))
        with self._lock:
            self._seen[node_id] = (time.monotonic(), rate)

    def read(self, node_id: str) -> LiveRate | None:
        with self._lock:
            found = self._seen.get(node_id)
        return found[1] if found and time.monotonic() - found[0] < KEEP_SECONDS else None
