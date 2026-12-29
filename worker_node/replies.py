"""Writes a schematic reply on this PC (coordinator/schematic_local.py queues them)."""

from coordinator.models import Stage, Task

from .jobs import Job
from .schemas import TaskPayload
from .thinking import Skill


async def run(executor, job: Job, task: Task) -> None:
    """The text goes to the coordinator only, never to a file here."""
    await executor._advance(job, Stage.ISOLATE)
    payload = TaskPayload.model_validate(task.payload)
    executor.choose_model(payload)  # Refused before the stage moves on.
    await executor._advance(job, Stage.RUN)
    ready = await executor.crew.prepare(job, task, payload, skill=Skill.PLAN)
    model = ready.model
    response = await executor._generate(job, payload.prompt, model, **ready.options)
    executor.jobs.check(job)
    await executor._report_usage(job, response)
    executor.jobs.check(job)
    await executor.client.reply(job.task_id, job.lease_id, response, model,
                                getattr(response, "truncated", False))
