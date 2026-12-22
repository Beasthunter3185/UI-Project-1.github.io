"""Reads the work under review and stores the answer, for cloud tasks (provider_runner.py)."""

import json
import time

from . import artifacts, db, ingest, outcomes
from .provider_client import ProviderUnavailable
from .routing import CLOUD_NODE


def parent_output(app, task) -> str:
    """The reviewed answer, from this machine's runs directory and hash-checked."""
    with app.state.db.transaction() as conn:
        source = outcomes.review_input(conn, task)
        row = source and source.artifact_id and db.artifact_row(
            conn, task.run_id, source.artifact_id)
    if not row:
        raise ParentUnavailable("parent output is not available")
    try:
        data = artifacts.resolve_inside(app.state.runs_root, row["rel_path"]).read_bytes()
        if artifacts.sha256(data) != row["sha256"]:
            raise ValueError("hash mismatch")
        return json.loads(data)["response"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ParentUnavailable("parent output is not readable") from None


class ParentUnavailable(ProviderUnavailable):
    """Waits like an outage, but no other model could help, so the task keeps its model."""


async def store(app, task, lease_id: str, prompt: str, response: str) -> None:
    result = {"task_id": task.task_id, "topic": task.topic, "model": task.model,
              "prompt": prompt, "response": response, "completed_at": time.time()}

    async def body():
        yield json.dumps(result, indent=2).encode()

    role, filename = task.role or "worker", f"{task.task_id}.json"
    proof = {"task_id": task.task_id, "node_id": CLOUD_NODE, "lease_id": lease_id}
    await ingest.ingest(app.state.db, app.state.runs_root, body(), "worker", proof,
                        {"run_id": task.run_id, "role": role, "kind": "output",
                         "filename": filename, "content_type": "application/json"})
