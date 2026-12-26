"""Stores token usage and adds it to the node, provider and limits responses.

Counts and timings only: never prompts, answers, keys or lease IDs. Nothing in routing reads
this table, so usage can never influence which provider runs a task.
"""

import logging
import time
from typing import Literal

from pydantic import BaseModel, computed_field

from . import leases, limits, providers
from .live import LiveRate
from .models import NodeStatus, Task
from .usage import Usage, WINDOW_SECONDS, rolling_tps

log = logging.getLogger(__name__)
KEEP_ROWS = 5000


class LastUsage(Usage):
    model: str | None = None
    backend: str
    created_at: float

    @computed_field
    def timing_kind(self) -> Literal["generation", "request"] | None:
        """What duration_seconds covers: generating only, or the whole request."""
        return {"backend": "generation", "wall": "request"}.get(self.duration_source)

    @computed_field
    def generation_tps(self) -> float | None:
        """This call's own speed. None unless the backend timed the generation itself."""
        if self.timing_kind != "generation" or self.output_tokens is None \
                or not self.duration_seconds:
            return None
        return self.output_tokens / self.duration_seconds


class _Telemetry(BaseModel):
    tokens_per_sec: float | None = None  # None: nothing measured in the last 30 s.
    last_usage: LastUsage | None = None


class NodeTelemetry(NodeStatus, _Telemetry):
    live: LiveRate | None = None  # Only while a model is writing (live.py).


class ProviderTelemetry(providers.Provider, _Telemetry):
    pass


def record(conn, task: Task, node_id: str, usage: Usage, now: float | None = None) -> None:
    """One row per attempt; a repeated report is ignored. Time is the coordinator's clock."""
    conn.execute(
        "INSERT OR IGNORE INTO token_usage (task_id, attempt, run_id, node_id, provider_id, "
        "backend, model, input_tokens, output_tokens, duration_seconds, duration_source, "
        "prompt_seconds, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (task.task_id, task.attempt, task.run_id, node_id, task.provider_id, task.backend,
         task.model or task.payload.get("model"), usage.input_tokens, usage.output_tokens,
         usage.duration_seconds, usage.duration_source, usage.prompt_seconds,
         time.time() if now is None else now))
    conn.execute("DELETE FROM token_usage WHERE usage_id <= "
                 "(SELECT MAX(usage_id) FROM token_usage) - ?", (KEEP_ROWS,))


def record_safe(database, task: Task, node_id: str, usage: Usage | None) -> None:
    """For the cloud runner: losing a metric must not cost a finished answer."""
    if usage is None:
        return
    try:
        with database.transaction() as conn:
            record(conn, task, node_id, usage)
    except Exception as exc:
        log.warning("task %s: usage not recorded (%s)", task.task_id, type(exc).__name__)


def _snapshot(conn, column: str, now: float | None = None) -> dict[str, dict]:
    """{id: telemetry fields}. A node's figures cover only the work it ran itself."""
    now = time.time() if now is None else now
    where = "provider_id IS NULL" if column == "node_id" else "provider_id IS NOT NULL"
    samples: dict[str, list] = {}
    for row in conn.execute(
            f"SELECT {column}, created_at, duration_seconds, output_tokens FROM token_usage "
            f"WHERE {where} AND created_at > ?", (now - WINDOW_SECONDS,)):
        samples.setdefault(row[0], []).append(tuple(row)[1:])
    latest = conn.execute(
        f"SELECT * FROM token_usage WHERE usage_id IN (SELECT MAX(usage_id) "
        f"FROM token_usage WHERE {where} GROUP BY {column})").fetchall()
    return {row[column]: {
        "tokens_per_sec": rolling_tps(samples.get(row[column], ()), now),
        "last_usage": LastUsage(**{name: row[name] for name in LastUsage.model_fields}),
    } for row in latest}


def nodes(conn) -> list[NodeTelemetry]:
    found = _snapshot(conn, "node_id")
    return [NodeTelemetry(**node.model_dump(), **found.get(node.node_id, {}))
            for node in leases.list_nodes(conn)]


def provider_list(conn) -> list[ProviderTelemetry]:
    found = _snapshot(conn, "provider_id")
    return [ProviderTelemetry(**row.model_dump(), **found.get(row.provider_id, {}))
            for row in providers.list_all(conn)]


def provider_limits(conn, limiter: limits.ProviderLimits) -> list[dict]:
    found = _snapshot(conn, "provider_id")
    return [{**row, "tokens_per_sec": found.get(row["provider_id"], {}).get("tokens_per_sec")}
            for row in limiter.snapshot(conn)]
