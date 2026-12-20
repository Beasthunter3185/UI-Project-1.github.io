"""Finds the output a review task is judging: this PC's copy, else the coordinator's."""

import logging
import re
from pathlib import Path

from coordinator.models import ReviewInput, Task

from .client import AuthError, CoordinatorClient, CoordinatorError
from .runner import TransientRunnerError
from .schemas import TaskResult

log = logging.getLogger(__name__)


class InputUnavailable(TransientRunnerError):
    """Nothing to review yet, so the task is released instead of judged blind."""


def _local(output_dir: Path, parent: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", parent):  # Used as a file name.
        return None
    try:
        text = (output_dir / f"{parent}.json").read_text(encoding="utf-8")
        return TaskResult.model_validate_json(text).response
    except (OSError, ValueError):
        return None


async def work_under_review(client: CoordinatorClient, task: Task, lease_id: str,
                            source: ReviewInput | None, output_dir: Path) -> str:
    """Return the parent's answer, or "" for a review with no parent."""
    parent = task.parent_task_id
    if not parent:
        return ""
    # A copy from another PC's attempt would be stale, so only trust our own.
    if source is None or source.parent_node_id in (None, client.node_id):
        found = _local(output_dir, parent)
        if found is not None:
            return found
    if source is not None and source.artifact_id:
        try:
            data = await client.download(task.run_id, source.artifact_id, task.task_id,
                                         lease_id, source.sha256)
            return TaskResult.model_validate_json(data).response
        except AuthError:
            raise
        except (CoordinatorError, ValueError) as exc:
            log.warning("task %s: could not fetch parent output: %s", task.task_id, exc)
    raise InputUnavailable("parent output is not available")
