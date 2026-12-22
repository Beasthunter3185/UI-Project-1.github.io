"""Keeps a model's answer when the connection to the coordinator is lost.

A large local model may write for an hour, and a lease lives for 60 s. When a lease ends only
because contact was lost, the model may go on writing for GRACE_SECONDS. The text is kept on
this PC and used if the same task comes back with the same question. Nothing else goes on
without a lease: no file in a repo is written, no check runs and nothing is uploaded.
"""

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path

from coordinator.usage import Completion

from .jobs import Job, Jobs
from .schemas import LeaseLost

log = logging.getLogger(__name__)
GRACE_SECONDS = 30 * 60
KEEP_SECONDS = 24 * 3600


def key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class Answers:
    def __init__(self, jobs: Jobs, folder: Path):
        self.jobs, self.folder = jobs, folder
        self._writing: asyncio.Task | None = None
        self._task_id = self._key = ""
        self._until: float | None = None  # Set while the model writes without a lease.

    def _check(self) -> None:
        if not self.jobs.compute_enabled:
            raise LeaseLost("compute is disabled")
        if self._until is not None and time.monotonic() >= self._until:
            raise LeaseLost("no contact with the coordinator for too long")

    def expire(self) -> None:
        """From the watchdog, because a model that is still loading never calls _check."""
        try:
            self._check()
        except LeaseLost as exc:
            if self._writing:
                log.warning("task %s: the model was stopped (%s)", self._task_id, exc)
            self.stop()

    def stop(self) -> None:
        if self._writing:
            self._writing.cancel()
        self._writing = self._until = None

    def keep_only(self, task_id: str) -> None:
        """One model at a time: work on another task ends what is still being written."""
        if self._task_id != task_id:
            self.stop()

    def _path(self, task_id: str) -> Path:
        return self.folder / f"{task_id}.json"

    def _load(self, task_id: str, wanted: str) -> str | None:
        try:
            found = json.loads(self._path(task_id).read_text(encoding="utf-8"))
            fresh = time.time() - found["saved_at"] < KEEP_SECONDS
            return found["text"] if fresh and found["key"] == wanted else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save(self, task_id: str, wanted: str, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for old in self.folder.glob("*.json"):
            if time.time() - old.stat().st_mtime > KEEP_SECONDS:
                old.unlink(missing_ok=True)
        partial = self._path(task_id).with_suffix(".tmp")
        partial.write_text(json.dumps({"key": wanted, "text": text, "saved_at": time.time()}),
                           encoding="utf-8")
        partial.replace(self._path(task_id))

    def discard(self, task_id: str) -> None:
        """The attempt ended, so the next one must ask again."""
        self._path(task_id).unlink(missing_ok=True)

    async def _write(self, task_id: str, wanted: str, generate) -> str:
        text = await generate(self._check)
        if text.strip() and not getattr(text, "truncated", False):
            try:
                await asyncio.to_thread(self._save, task_id, wanted, text)
            except OSError as exc:  # Only the safety net is lost, not the answer.
                log.warning("task %s: answer not kept on disk (%s)", task_id, exc)
        return text

    async def get(self, job: Job, wanted: str, generate) -> str:
        """The kept answer, else what the model writes. generate(check) asks the model."""
        saved = await asyncio.to_thread(self._load, job.task_id, wanted)
        if saved is not None:
            log.info("task %s: using the answer kept from before", job.task_id)
            return Completion(saved)  # No usage: it was not measured in this attempt.
        if self._writing is None or self._writing.done() or self._key != wanted:
            self.stop()
            self._task_id, self._key = job.task_id, wanted
            self._writing = asyncio.create_task(self._write(job.task_id, wanted, generate))
            # Read the result even if nobody waits any more, or asyncio reports it as lost.
            self._writing.add_done_callback(lambda t: t.cancelled() or t.exception())
        self._until = None
        writing = self._writing
        try:
            return await asyncio.shield(writing)
        except asyncio.CancelledError:
            if job.lost_contact and self._writing is writing:
                self._until = time.monotonic() + GRACE_SECONDS
                log.warning("task %s: no contact; the model may finish its answer", job.task_id)
            else:
                writing.cancel()
                if self._writing is writing:
                    self._writing = None
            raise
