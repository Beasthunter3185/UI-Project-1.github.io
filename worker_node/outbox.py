"""Results whose upload failed, kept under output/ until they can be delivered.

output/<task_id>.json is the result; output/pending/<task_id>.json marks it unsent.
"""

import asyncio
import hashlib
import json
import logging
from pathlib import Path

from .client import AuthError, CoordinatorClient, CoordinatorError, UploadRejected
from .jobs import Jobs
from .schemas import LeaseLost

log = logging.getLogger(__name__)


class Outbox:
    def __init__(self, client: CoordinatorClient, jobs: Jobs, output_dir: Path):
        self.client, self.jobs, self.output_dir = client, jobs, output_dir
        self.pending = output_dir / "pending"

    def add(self, task_id: str, run_id: str, role: str) -> None:
        self.pending.mkdir(parents=True, exist_ok=True)
        marker = self.pending / f"{task_id}.json"
        partial = marker.with_suffix(".tmp")
        partial.write_text(json.dumps({"run_id": run_id, "role": role}), encoding="utf-8")
        partial.replace(marker)

    def discard(self, task_id: str) -> None:
        (self.pending / f"{task_id}.json").unlink(missing_ok=True)

    async def sweep(self) -> None:
        """Try each pending result once. Only a rejected token is allowed to escape."""
        for marker in sorted(self.pending.glob("*.json")):
            if not self.jobs.compute_enabled:
                return  # Secondary PC work needs compute ON.
            try:
                await self._deliver(marker.stem)
            except AuthError:
                raise
            except (CoordinatorError, LeaseLost) as exc:
                log.warning("task %s: still pending (%s)", marker.stem, exc)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("task %s: dropping unreadable outbox entry (%s)", marker.stem, exc)
                self.discard(marker.stem)

    async def _deliver(self, task_id: str) -> None:
        entry = json.loads((self.pending / f"{task_id}.json").read_text(encoding="utf-8"))
        data = await asyncio.to_thread((self.output_dir / f"{task_id}.json").read_bytes)
        grant = await self.client.upload_lease(task_id, hashlib.sha256(data).hexdigest())
        if grant.status == "granted":
            try:
                await self.client.upload(entry["run_id"], task_id, grant.lease.lease_id,
                                         entry["role"], f"{task_id}.json", data)
            except UploadRejected as exc:
                log.warning("task %s: coordinator rejected the result (%s)", task_id, exc)
        elif grant.status == "refused":
            log.warning("task %s: result no longer wanted; file kept locally", task_id)
        self.discard(task_id)
