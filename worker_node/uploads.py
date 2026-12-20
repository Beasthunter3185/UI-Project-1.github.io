"""Best-effort upload of a finished result; the local file stays either way."""

import asyncio
import logging
from pathlib import Path

from coordinator.artifacts import MAX_ARTIFACT_BYTES
from coordinator.models import Task

from .client import CoordinatorClient, CoordinatorError, UploadRejected
from .jobs import Job, Jobs

log = logging.getLogger(__name__)
ATTEMPTS = 3
DEFAULT_ROLE = "worker"  # For tasks that name no role.


async def upload_result(client: CoordinatorClient, jobs: Jobs, job: Job, task: Task,
                        path: Path, retry_delay: float) -> tuple[str | None, bool]:
    """Return (None, False) on success, else (why it is only local, worth retrying).

    Retrying is safe: the coordinator keys artifacts on (run, task, kind,
    filename) and overwrites. LeaseLost propagates and stops the job.
    """
    data = await asyncio.to_thread(path.read_bytes)
    if len(data) > MAX_ARTIFACT_BYTES:
        return f"result is {len(data)} bytes, over the {MAX_ARTIFACT_BYTES} byte limit", False
    for attempt in range(1, ATTEMPTS + 1):
        jobs.check(job)  # Compute ON and lease live before every try.
        try:
            await client.upload(task.run_id, task.task_id, job.lease_id,
                                task.role or DEFAULT_ROLE, path.name, data)
            return None, False
        except UploadRejected as exc:
            return str(exc), False
        except CoordinatorError as exc:
            log.warning("task %s: upload attempt %d failed: %s", task.task_id, attempt, exc)
            if attempt < ATTEMPTS:
                await asyncio.sleep(retry_delay * attempt)
    return f"upload failed after {ATTEMPTS} attempts", True
