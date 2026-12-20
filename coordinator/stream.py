"""Fans committed events out to live subscribers, one asyncio.Queue per client.

Payloads are built from an explicit list of fields, so lease IDs, keys and free
text can never leak into the stream.
"""

import asyncio
import json
import logging
import time

from . import db
from .models import NODE_ONLINE_TTL_SECONDS

log = logging.getLogger(__name__)

POLL_SECONDS = 0.5
QUEUE_SIZE = 256
_NODE_EVENTS = {"node.registered", "node.compute", "node.roles", "node.capabilities"}


def to_message(conn, event_type: str, data: dict) -> tuple[str, dict] | None:
    """Translate a stored event into (public name, current state), or skip it."""
    if event_type in _NODE_EVENTS:
        row = db.node_row(conn, data["node_id"])
        if row is None:
            return None
        roles = db.role_rows(conn, row["node_id"])
        body = {key: row[key] for key in ("node_id", "active_model", "backend", "vram_mb")}
        body |= {"compute_enabled": bool(row["compute_enabled"]),
                 "online": row["last_seen"] > time.time() - NODE_ONLINE_TTL_SECONDS,
                 "approved_roles": [r["role"] for r in roles if r["approved"]]}
        return "node.updated", body
    if event_type == "run.stage":
        return "run.stage_changed", {k: data[k] for k in ("run_id", "stage", "status")}
    if event_type in ("task.done", "task.failed"):
        row = db.task_row(conn, data["task_id"])
        return row and ("task.completed", {key: row[key] for key in (
            "task_id", "run_id", "role", "status", "verdict", "attempt")})
    if event_type == "artifact.stored":
        row = db.artifact_row(conn, data["run_id"], data["artifact_id"])
        return row and ("artifact.ingested", {key: row[key] for key in (
            "artifact_id", "run_id", "task_id", "role", "kind", "filename",
            "size_bytes", "sha256")})
    return None


class Broker:
    """Polls the events table only while somebody is listening.

    No replay: a client that (re)connects should refetch /nodes and /runs.
    """

    def __init__(self, database: db.Database):
        self.database = database
        self.clients: set[asyncio.Queue] = set()
        self._pump_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()  # So two first subscribers start one pump.

    def _latest_id(self) -> int:
        conn = db.connect(self.database.path)
        try:
            return conn.execute("SELECT IFNULL(MAX(id), 0) FROM events").fetchone()[0]
        finally:
            conn.close()

    def _read(self, cursor: int) -> tuple[list, int]:
        messages = []
        rows = self.database.events_after(cursor)
        conn = db.connect(self.database.path)
        try:
            for row in rows:
                cursor = row["id"]
                message = to_message(conn, row["type"], json.loads(row["data"]))
                if message:
                    messages.append(message)
        finally:
            conn.close()
        return messages, cursor

    async def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)
        async with self._lock:
            if self._pump_task is None:
                cursor = await asyncio.to_thread(self._latest_id)
                self._pump_task = asyncio.create_task(self._pump(cursor))
            self.clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.clients.discard(queue)
        if not self.clients:
            self.close()

    def close(self) -> None:
        if self._pump_task is not None:
            self._pump_task.cancel()
            self._pump_task = None

    def publish(self, message: tuple[str, dict]) -> None:
        for queue in list(self.clients):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                # Too slow: end its stream (None) rather than silently skip events.
                self.clients.discard(queue)
                queue.get_nowait()
                queue.put_nowait(None)

    async def _pump(self, cursor: int) -> None:
        while True:
            try:
                messages, cursor = await asyncio.to_thread(self._read, cursor)
                for message in messages:
                    self.publish(message)
            except Exception:
                log.exception("event pump failed")
            await asyncio.sleep(POLL_SECONDS)
