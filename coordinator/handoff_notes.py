"""What one task passes to the next in a text run, added to the prompt as the task is handed out.

The stored task is never changed: only the copy a worker or cloud provider receives. Repo runs
are left alone, because their parts share files and use section notes (worker_node/notes.py).
Every limit below says so in the text when it applies; nothing is dropped silently.
"""

import json
import re
from pathlib import Path

from . import artifacts, db
from .models import Task, TaskStatus

HEADING = "HANDOFF NOTES:"
MAX_NOTES, MAX_PREVIOUS = 2_000, 8_000  # Characters, per earlier part and per previous answer.
ASK = ("\n\nAnother part of this project depends on yours. After your answer, add a section that "
       f"starts with the line {HEADING} and lists, in a few short lines, the names and signatures "
       "it can call, file names, and anything still unfinished.")
NAME_FILES = ("\n\nIf you write code, put each file in its own code block, with its complete content, and "
              "write only the file's path on the line right above the block.")
_NOTES = re.compile(r"^[#>*\s_`]*HANDOFF NOTES[\s*_`]*:[*_`]*", re.I | re.M)
# Models often write it as a heading without the colon ("### Problems"), so a line of its own counts too.
_PROBLEMS = re.compile(r"^[#>*\s_`]*PROBLEMS(?:[\s*_`]*:[*_`]*|[ \t*_`]*$)", re.I | re.M)
_VERDICT = re.compile(r"^[#>*\s_`]*VERDICT\b.*", re.I | re.M | re.S)
_DEFINITION = re.compile(r"^[ \t]*(?:export\s+)?(?:async\s+)?(?:def|class|function)\s+\w+.*$", re.M)


def notes_from(answer: str) -> str:
    """The part's own notes, else the definitions found in its answer."""
    found = list(_NOTES.finditer(answer))
    text = answer[found[-1].end():].strip() if found else ""
    if not text:
        defined = "\n".join(line.strip() for line in _DEFINITION.findall(answer))
        text = "(It wrote no notes. These definitions were found in its answer.)\n" + defined \
            if defined else "(It wrote no notes, and no definitions were found.)"
    return text if len(text) <= MAX_NOTES else text[:MAX_NOTES] + "\n[notes cut here]"


def problems(critique: str) -> str:
    """Only the reviewer's problem list. The whole review if it did not write one."""
    found = list(_PROBLEMS.finditer(critique))
    listed = _VERDICT.sub("", critique[found[-1].end():]).strip() if found else ""
    return listed or critique


def _answer(conn, root: Path, run_id: str, task_id: str) -> str | None:
    """A task's latest saved answer. None if it never reached this machine."""
    return saved(conn, root, run_id, task_id, "response")


def saved(conn, root: Path, run_id: str, task_id: str, field: str) -> str | None:
    """One field of a task's latest saved answer, hash-checked. None if it never reached this machine."""
    row = db.find_artifact(conn, run_id, task_id, "output", f"{task_id}.json")
    if not row:
        return None
    try:
        data = artifacts.resolve_inside(root, row["rel_path"]).read_bytes()
        if artifacts.sha256(data) != row["sha256"]:
            return None
        value = json.loads(data)[field]
        return None if value is None else str(value)
    except (OSError, ValueError, KeyError, TypeError, artifacts.UnsafePath):
        return None


def _earlier(conn, root: Path, task: Task, rows: list, wanted: list) -> str:
    out = ""
    for name in wanted:
        for row in rows:
            payload = json.loads(row["payload"])
            if (row["role"] == "developer" and payload.get("sub_loop_id") == name
                    and row["status"] == TaskStatus.DONE):
                answer = _answer(conn, root, task.run_id, row["task_id"])
                notes = notes_from(answer) if answer is not None else \
                    "(Its answer is only on the PC that wrote it, so there are no notes.)"
                out += f"\n\nFrom the earlier part '{name}', which yours builds on:\n{notes}"
    return out


def prepare(conn, root: Path, task: Task | None) -> Task | None:
    """The task as it should be sent out: earlier notes, previous answer, short problem list."""
    if task is None or not task.run_id or task.repo_id or "prompt" not in task.payload:
        return task
    rows = db.task_rows_for_run(conn, task.run_id)
    payload = dict(task.payload)
    # A reviewer needs what its developer was told, or it would fail calls to earlier parts.
    subject = payload
    if payload.get("review") and task.parent_task_id:
        parent = db.task_row(conn, task.parent_task_id)
        subject = json.loads(parent["payload"]) if parent else {}
    prompt = payload["prompt"] + _earlier(conn, root, task, rows, subject.get("depends_on") or [])
    if not payload.get("review"):
        if task.role == "developer":
            prompt += NAME_FILES  # dashboard/code-files.js turns the blocks into files.
        mine = payload.get("sub_loop_id")
        if mine and any(mine in (json.loads(r["payload"]).get("depends_on") or []) for r in rows):
            prompt += ASK
        if payload.get("critique"):
            previous = _answer(conn, root, task.run_id, task.task_id)
            if previous and len(previous) <= MAX_PREVIOUS:
                prompt += f"\n\nYour previous answer:\n{previous}"
            elif previous:
                prompt += ("\n\nYour previous answer was too long to include in full. Its notes:\n"
                           + notes_from(previous))
            payload["critique"] = problems(payload["critique"])
    payload["prompt"] = prompt
    return task.model_copy(update={"payload": payload})
