"""The closing report of a finished run, written by code from what is on record: what changed, which
checks ran, what the reviewers said, and what nobody tested. No model writes any of it.

Functions take a connection inside Database.transaction(). Reasons and paths are quoted data: one line
each, shown with textContent by the page and through reports._cell in summary.md.
"""

import json
import re
from pathlib import Path

from pydantic import BaseModel

from . import baseline, combine, db, handoff_notes, leases, overrides
from .models import TaskStatus, Verdict
from .run_story import _line

MOST_FILES = 40
_FILE = re.compile(r"^diff --git a/(.+?) b/(.+)$", re.M)


class Section(BaseModel):
    title: str
    lines: list[str]


class Report(BaseModel):
    sections: list[Section]


def final_work(conn, run_id: str) -> list:
    """The developer tasks whose result stands: the combination if there is one, else every part."""
    done = [leases.to_task(r) for r in db.task_rows_for_run(conn, run_id)
            if r["role"] in (None, "developer") and r["status"] == TaskStatus.DONE]
    done = [t for t in done if not t.payload.get("review")]
    return [t for t in done if combine.is_combined(t)] or done


def _files(answer: str) -> list[str]:
    """Changed files with their line counts, from the verified diff a worker uploaded."""
    _, _, diff = answer.partition("\nDiff:\n")
    out, starts = [], list(_FILE.finditer(diff))
    for here, after in zip(starts, [*starts[1:], None]):
        body = diff[here.end():after.start() if after else None]
        lines = body.splitlines()
        plus = sum(line.startswith("+") and not line.startswith("+++") for line in lines)
        minus = sum(line.startswith("-") and not line.startswith("---") for line in lines)
        what = "new, " if "\nnew file mode" in body else "deleted, " if "\ndeleted file mode" in body else ""
        out.append(f"{here[2]} ({what}+{plus} -{minus})")
    return out


def _changed(conn, root: Path, run, work: list) -> list[str]:
    lines = []
    for task in work:
        answer = handoff_notes._answer(conn, root, run["run_id"], task.task_id) or ""
        if run["repo_id"]:
            files = _files(answer)
            lines += files[:MOST_FILES] or ["The list of files is only on the PC that did the work."]
            if len(files) > MOST_FILES:
                lines.append(f"and {len(files) - MOST_FILES} more files")
        else:
            lines.append(f"{task.payload.get('sub_loop_id') or 'The answer'}: {len(answer.split())} words of text"
                         if answer else "The answer is only on the PC that wrote it.")
    return lines


def passing(conn, work: list) -> set[str]:
    """Checks that passed on every one of these finished tasks."""
    each = [{g["check_name"] for g in conn.execute(
        "SELECT check_name FROM gate_results WHERE task_id = ? AND attempt = ? AND status = 'passed'",
        (task.task_id, task.attempt))} for task in work]
    return set.intersection(*each) if each else set()


def _before(conn, work: list) -> tuple[list[str], list[str]]:
    """What failed on the starting commit: (mended by this run, still not passing)."""
    now, mended, broken = passing(conn, work), [], []
    found = baseline.read(conn, work[0].run_id) if work else None
    for check in (found or {}).get("checks", []):
        if check["status"] != "passed":
            what = check["name"] + (f" ({', '.join(check['failing'][:3])})" if check["failing"] else "")
            (mended if check["name"] in now else broken).append(what)
    return mended, broken


def _checks(conn, work: list) -> list[str]:
    lines = [f"Failed before this run, passes now: {what}. Nothing is left to fix there." for what in _before(conn, work)[0]]
    for task in work:
        for g in conn.execute("SELECT * FROM gate_results WHERE task_id = ? AND attempt = ? ORDER BY gate_id",
                              (task.task_id, task.attempt)):
            lines.append(f"{g['check_name']} {g['status']} in {g['duration_seconds']:.0f} s on {g['node_id']}, commit {g['head_sha'][:12]}")
    return lines


def _model(conn, task) -> str:
    """The model that really answered, if the worker said so: a task without one used the PC's default."""
    used = conn.execute("SELECT model FROM token_usage WHERE task_id = ? AND attempt = ?", (task["task_id"], task["attempt"])).fetchone()
    return task["model"] or (used and used["model"]) or "default model"


def _reviews(conn, run_id: str) -> tuple[list[str], int]:
    taken = {(o.task_id, o.attempt): o.reason for o in overrides.accepted(conn, run_id)}
    lines, overruled = [], 0
    for r in db.task_rows_for_run(conn, run_id):
        payload = json.loads(r["payload"])
        if not payload.get("review"):
            continue
        part = f" on {payload['sub_loop_id']}" if payload.get("sub_loop_id") else ""
        words = {Verdict.PASS: "passed it", Verdict.WARN: "passed it with a warning"}.get(r["verdict"], f"said {r['verdict']}")
        text = f"{r['role'] or 'reviewer'}{part}: {words} ({_model(conn, r)})"
        if (r["task_id"], r["attempt"]) in taken:
            overruled += 1
            text += f"; you accepted the work anyway: {_line(taken[r['task_id'], r['attempt']], 200)}"
        lines.append(text)
    return lines, overruled


def write(conn, root: Path, run_id: str) -> Report | None:
    """None while the run is not finished."""
    run = db.run_row(conn, run_id)
    if run["status"] != "completed":
        return None
    work = final_work(conn, run_id)
    checks, (reviews, overruled) = _checks(conn, work), _reviews(conn, run_id)
    untested = ["Nobody started the program and used it. Try the thing you asked for yourself."]
    if not checks:
        untested.append("No automatic check ran." if run["repo_id"] is None else "No check result is on record.")
    untested += [f"Failed before this run and not checked again since: {what}." for what in _before(conn, work)[1]]
    if not reviews:
        untested.append("No model reviewed the work.")
    if overruled:
        untested.append(f"A reviewer's objection stands: you overruled {overruled}.")
    failures = sum(r["failures"] for r in db.task_rows_for_run(conn, run_id))
    tries = [f"It was sent back {failures} time(s) before it was good enough."] if failures else []
    return Report(sections=[
        Section(title="What changed", lines=(_changed(conn, root, run, work) or ["Nothing is on record."]) + tries),
        Section(title="Checks", lines=checks or ["None."]),
        Section(title="Reviews", lines=reviews or ["None."]),
        Section(title="Not tested", lines=untested)])
