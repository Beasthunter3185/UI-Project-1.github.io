"""Local view of compute permission and leases; decides which jobs may keep running."""

import asyncio
import logging
import time
from dataclasses import dataclass

from coordinator.models import HeartbeatResponse

from .schemas import LeaseLost

log = logging.getLogger(__name__)


@dataclass
class Job:
    lease_id: str
    task_id: str
    deadline: float  # time.monotonic() value
    runner_task: asyncio.Task | None = None
    lost_contact: bool = False  # Its lease ran out unrenewed; nobody took it away.


class Jobs:
    def __init__(self, lease_ttl: float):
        self.lease_ttl = lease_ttl
        self.compute_enabled = False  # OFF until the coordinator says otherwise.
        self._jobs: dict[str, Job] = {}

    # Deadlines count from when the request was SENT, on this machine's monotonic
    # clock. That is never later than the coordinator's expiry, whatever the two
    # wall clocks say.

    def add(self, lease_id: str, task_id: str, sent_at: float) -> Job:
        job = self._jobs[lease_id] = Job(lease_id, task_id, sent_at + self.lease_ttl)
        return job

    def lease_ids(self) -> list[str]:
        return list(self._jobs)

    def check(self, job: Job) -> None:
        if not self.compute_enabled:
            raise LeaseLost("compute is disabled")
        if job.lease_id not in self._jobs or time.monotonic() >= job.deadline:
            raise LeaseLost("lease is no longer held")

    def apply_heartbeat(self, sent_ids: list[str], sent_at: float,
                        reply: HeartbeatResponse) -> None:
        self.compute_enabled = reply.compute_enabled
        if not reply.compute_enabled:
            self.cancel_all("compute disabled")
            return
        self.expire()  # A late reply must not revive a job past its deadline.
        active = set(reply.active_lease_ids)
        # Only judge IDs that were sent: a lease claimed while this heartbeat was
        # in flight is rightly absent from the reply.
        for lease_id in sent_ids:
            if lease_id not in active:
                self.cancel(lease_id, "lease dropped by coordinator")
            elif lease_id in self._jobs:
                self._jobs[lease_id].deadline = sent_at + self.lease_ttl

    def expire(self) -> None:
        now = time.monotonic()
        for job in list(self._jobs.values()):
            if now >= job.deadline:
                job.lost_contact = True
                self.cancel(job.lease_id, "lease TTL expired")

    def cancel(self, lease_id: str, reason: str) -> asyncio.Task | None:
        job = self._jobs.pop(lease_id, None)
        if job is None:
            return None
        log.warning("cancelling task %s: %s", job.task_id, reason)
        if job.runner_task is not None:
            job.runner_task.cancel()
        return job.runner_task

    def cancel_all(self, reason: str) -> list[asyncio.Task]:
        tasks = [self.cancel(lease_id, reason) for lease_id in self.lease_ids()]
        return [task for task in tasks if task is not None]

    def remove(self, lease_id: str) -> None:
        self._jobs.pop(lease_id, None)
