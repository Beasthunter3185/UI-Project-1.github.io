"""Writes a schematic reply on this PC (coordinator/schematic_local.py queues them)."""

from coordinator.models import Stage, Task

from .jobs import Job
from .schemas import TaskPayload


async def run(executor, job: Job, task: Task) -> None:
    """The text goes to the coordinator only, never to a file here."""
    await executor._advance(job, Stage.ISOLATE)
    payload = TaskPayload.model_validate(task.payload)
    model = executor.choose_model(payload)
    await executor._advance(job, Stage.RUN)
    response = await executor._generate(job, payload.prompt, model)
    executor.jobs.check(job)
    await executor._report_usage(job, response)
    executor.jobs.check(job)
    await executor.client.reply(job.task_id, job.lease_id, response, model,
                                getattr(response, "truncated", False))
