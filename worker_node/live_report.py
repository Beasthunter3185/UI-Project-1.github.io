"""While a model writes, tell the coordinator how far it is. Only for display."""

import asyncio
import logging
import time

log = logging.getLogger(__name__)
LIVE_SECONDS = 2


def start(client, runner, job) -> asyncio.Task | None:
    """None for a runner that does not count what it streams: nothing to report."""
    return asyncio.create_task(_report(client, runner, job)) if hasattr(runner, "streamed") else None


async def _report(client, runner, job) -> None:
    """Runs beside one generation and is cancelled with it. Any error just ends the reports."""
    started = time.monotonic()
    try:
        while True:
            await asyncio.sleep(LIVE_SECONDS)
            if runner.streamed:
                await client.report_live(job.task_id, job.lease_id, runner.streamed,
                                         time.monotonic() - started)
    except Exception as exc:  # An older coordinator answers 404. The job itself carries on.
        log.debug("task %s: live progress stopped (%s)", job.task_id, exc)
