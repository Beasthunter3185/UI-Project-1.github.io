"""Run the policy's checks once on the unchanged starting commit and report only names.

A repo run that is doomed from the start (a test that already fails, a folder that is behind
GitHub) otherwise spends all its attempts before anyone can tell. This never stops a task: it
must not cost an attempt, and a failure here is only logged.
"""

import logging
import re

from coordinator.baseline_models import BaselineCheck, BaselineReport
from coordinator.gate_models import CheckResult

from .repo_task import RepoTask

log = logging.getLogger(__name__)
_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)
_LAST = re.compile(r"^=*\s*(\d+ (?:failed|passed|error)[^=\n]*?)\s*=*$", re.M)


def names(result: CheckResult) -> list[str]:
    """Test ids such as tests/test_checkout.py::test_total, from pytest's short summary."""
    if result.failing is not None:
        return [name[:200] for name in result.failing][:30]
    if result.name != "pytest":
        return []
    found = []
    for name in _FAILED.findall(result.output):
        if name not in found:
            found.append(name)
    return found[:30]


def summary(result: CheckResult) -> str:
    """Pytest's closing line, such as "1 failed, 1 warning in 0.09s"; the exit state otherwise."""
    last = _LAST.findall(result.output)
    return last[-1][:300] if last else (result.output.strip().splitlines() or [""])[-1][:300]


def checks_of(results: list[CheckResult]) -> list[BaselineCheck]:
    return [BaselineCheck(name=r.name, status=r.status,
                          failing=names(r) if r.status != "passed" else [],
                          summary="" if r.status == "passed" else summary(r)) for r in results]


async def report(work: RepoTask, client, job) -> None:
    """Best effort, once per run: only on the commit the branch started from."""
    try:
        if not work.repo.policy.checks or not await work.at_base():
            return
        results = await work.verify_base()
        subject, when = await work.describe_base()
        await client.report_baseline(job.task_id, job.lease_id, BaselineReport(
            node_id=client.node_id, lease_id=job.lease_id, base_sha=work.tree.base_sha,
            subject=subject, committed_at=when, checks=checks_of(results)))
    except Exception as exc:  # noqa: BLE001 - this is a heads-up and must never fail the task.
        log.info("task %s: baseline not reported (%s)", work.task.task_id, type(exc).__name__)
