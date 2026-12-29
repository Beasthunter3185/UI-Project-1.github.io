"""Before the code: the same model writes tests from the words of the task, and they are committed first.

Off unless the crew file says "tests_first": true (docs/crew.md). Such a test is one "this run added", so the
rules for those hold: the checks run it, the model may correct it while it writes the code, and may not simply
delete it. This step only ever adds: if it gives nothing usable, the task goes on without it, and no attempt is lost.
"""

import asyncio
import logging

from . import lookups
from .lookup_texts import FORMAT
from .repo_task import RepoTask
from .runner import PromptTooLong, RunnerError

log = logging.getLogger(__name__)

_ASK = f"""

Do NOT do the task yet. First write only tests for it, for pytest, in one or two new files such as
tests/test_<subject>_spec.py. Another step writes the code afterwards and has to pass them.
- Go through the request, and the docstrings and comments it is about, sentence by sentence. Write a test for each
  thing they promise: every example, the limits, empty and wrong input, the order, and what must stay unchanged.
- Work out each expected value by hand from those words. Not from the present code: it may be wrong or missing.
- Do not test what the words leave open, such as the text of an error message.
- No network, no waiting, no files outside pytest's tmp_path.
Return only the new test files, each exactly like this:
{FORMAT}"""
NOTE = """

Tests for this task were written first, from its words alone: {names}. They are shown below and run with the
checks. Write the code so that they pass. If one of them contradicts the request, the request decides: correct
that test and return its whole file too."""


def wanted(work: RepoTask, payload, failures: int) -> bool:
    """A first try at ordinary work whose checks run pytest, and that may add a test file."""
    return (failures == 0 and not payload.critique and not work.repo.combine and not work.conflict
            and any(c.name == "pytest" for c in work.repo.policy.checks)
            and (not work.allowed or work.may_add_tests()))


async def add(executor, job, task, work: RepoTask, payload, ready) -> list[str]:
    """Names of the test files that were committed, if any."""
    crew = executor.crew.file
    if not (crew and crew.tests_first and wanted(work, payload, task.failures) and await work.at_base()):
        return []  # Not at its base: they were written before the connection was lost.
    prompt = await work.brief(ready.notes) + _ASK
    looks = lookups.Lookups(lookups.room_for(executor.settings.context_tokens, prompt))
    question = ["tests first", payload.prompt, work.allowed, work.tree.base_sha]

    async def ask(extra: str, asked: list) -> str:
        executor.jobs.check(job)
        return await executor._answer(job, task, prompt + extra, ready.model, *question, *([asked] if asked else []),
                                      options=ready.options)
    try:
        answer = await lookups.converse(looks, work.tree, ask, PromptTooLong, None, lambda: executor.jobs.check(job))
    except RunnerError as exc:  # LeaseLost is not one of these, and stops the job.
        log.warning("task %s: no tests were written first (%s)", task.task_id, type(exc).__name__)
        return []
    executor.jobs.check(job)
    names = [] if getattr(answer, "truncated", False) else await asyncio.to_thread(work.add_tests, answer)
    log.info("task %s: tests written first: %s", task.task_id, ", ".join(names) or "none usable")
    return names
