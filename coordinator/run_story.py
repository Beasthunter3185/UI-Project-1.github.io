"""The run story: what happened in a run, in order and in plain words, and where it stopped.

Built only from what the coordinator already records (the events log, tasks, token usage), so
it needs no new table and explains runs made before it existed. Read-only.
Reasons in events can quote a model or a check, so they stay data: shortened to one line, never
interpreted, and shown by the dashboard with textContent only.
"""

import json
from typing import Literal

from pydantic import BaseModel

from . import db, leases, overrides
from .routing import CLOUD_NODE

Tone = Literal["ok", "info", "warn", "fail"]
MAX_STEPS = 400  # The newest ones, if a run has more.

REQUEUED = {
    "lease_expired": "the PC stopped answering (offline, asleep or crashed)",
    "node_registered": "the PC's worker restarted",
    "compute_disabled": "compute was turned OFF",
    "role_revoked": "the PC's role was withdrawn",
    "run_removed": "the run was removed",
    "model_changed": "it moved to another model",
    "attempt_failed": "the attempt failed and it will be tried again",
    "rework": "a reviewer sent it back",
    "awaiting_rework": "the work it reviews is being redone",
    "unblocked": "you unblocked the run",
}
ITEMS = {
    "schema_needs_approval": "the plan waits for your approval in Alerts",
    "retries_exhausted": "a task used up its retries",
    "node_offline_mid_loop": "a PC went offline in the middle of a task",
    "reenter_key": "a provider key must be entered again",
    "review_blocked": "a reviewer blocked the work and you decide",
    "repo_setup_suggested": "a repo setup is suggested",
}
STAGE_WORDS = {"RUN": "Started work on the {role} step", "GOVERN": "Checking the {role} step's result"}


class Step(BaseModel):
    at: float
    who: str  # A PC's name, "cloud (label)", "coordinator" or "you".
    what: str
    tone: Tone = "info"
    task_id: str | None = None
    role: str | None = None
    attempt: int | None = None  # Which time a PC or model took the task, when known.
    detail: str = ""  # The reason given, for a failure: quoted data, one line.


class Usage(BaseModel):
    task_id: str
    role: str | None
    attempt: int
    who: str
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    seconds: float | None
    tokens_per_sec: float | None


class RunStory(BaseModel):
    run_id: str
    topic: str
    stage: str
    status: str
    headline: str  # One line: done, stopped where and why, or what it is doing now.
    next_step: str  # What the operator can do, or "" when nothing is needed.
    stopped_at: Step | None = None  # The step where a BLOCKED run stopped.
    steps: list[Step]
    usage: list[Usage]
    truncated: bool = False  # Older steps were left out.


def _line(value, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


class _Teller:
    def __init__(self, conn, run_id: str):
        self.tasks = {r["task_id"]: dict(r) for r in db.task_rows_for_run(conn, run_id)}
        self.labels = {r["provider_id"]: r["label"] for r in conn.execute(
            "SELECT provider_id, label FROM providers")}
        self.attempts: dict[str, int] = {}

    def who(self, node_id: str | None, task_id: str | None = None) -> str:
        if node_id == CLOUD_NODE:
            label = self.labels.get((self.tasks.get(task_id) or {}).get("provider_id"))
            return f"cloud ({label})" if label else "cloud"
        return node_id or "coordinator"

    def role(self, task_id: str | None) -> str:
        return (self.tasks.get(task_id) or {}).get("role") or "task"

    def tell(self, ts: float, kind: str, d: dict) -> Step | None:
        tid, role = d.get("task_id"), self.role(d.get("task_id"))
        step = lambda who, what, tone="info", detail="": Step(  # noqa: E731
            at=ts, who=who, what=what, tone=tone, task_id=tid, role=role if tid else None,
            attempt=self.attempts.get(tid), detail=detail)
        node = self.who(d.get("node_id"), tid)
        if kind == "run.created":
            return step("you", f"Started the run: {_line(d.get('topic'), 120)}")
        if kind == "loop_schema.submitted":
            ask = ", waiting for your approval" if d.get("requires_approval") else ""
            return step("you", f"A plan with {d.get('sub_loops')} part(s) was submitted{ask}")
        if kind in ("loop_schema.approved", "loop_schema.rejected"):
            return step("you", f"The plan was {kind.split('.')[1]}", "ok" if "approved" in kind else "warn")
        if kind == "task.created":
            return step("coordinator", f"Queued the {role} step: {_line(self.tasks.get(tid, {}).get('topic'), 120)}")
        if kind == "task.leased":
            n = self.attempts[tid] = self.attempts.get(tid, 0) + 1
            return step(node, f"Picked up the {role} step (attempt {n})")
        if kind == "task.stage" and d.get("to_stage") in STAGE_WORDS:
            return step(node, STAGE_WORDS[d["to_stage"]].format(role=role))
        if kind == "gate.recorded":
            checks = ", ".join(f"{name} {status}" for name, status in (d.get("checks") or {}).items())
            ok = d.get("passed")
            return step("coordinator", f"Automatic checks {'passed' if ok else 'failed'}: {checks or 'none'}",
                        "ok" if ok else "fail", "" if ok else f"automatic checks failed ({checks})")
        if kind == "task.verdict":
            verdict = d.get("verdict") or "?"
            tone = {"PASS": "ok", "WARN": "warn"}.get(verdict, "fail")
            reason = _line(d.get("problem") or d.get("reason"))
            return step(node, f"The {role} step's result: {verdict}" + (f" ({reason})" if reason else ""), tone,
                        f"{verdict}" + (f", {reason}" if reason else ""))
        if kind == "task.rework":
            if d.get("exhausted"):
                return step("coordinator", "A reviewer rejected the work again and the retries are used up",
                            "fail", "a reviewer rejected it and the retries are used up")
            return step("coordinator", f"A reviewer sent the {role} work back to be redone", "warn")
        if kind == "task.requeued":
            why = REQUEUED.get(d.get("reason"), _line(d.get("reason"), 80) or "no reason given")
            tone = "warn" if d.get("reason") in ("lease_expired", "node_registered", "attempt_failed") else "info"
            return step(node if d.get("node_id") else "coordinator",
                        f"The {role} step went back in the queue: {why}", tone)
        if kind == "task.failed":
            why = _line(d.get("reason")) or "no reason given"
            return step(node, f"The {role} step failed: {why}", "fail", why)
        if kind == "task.done":
            return step(node, f"Finished the {role} step", "ok")
        if kind == "task.model_changed":
            return step("coordinator", f"Moved the {role} step from {d.get('from_model') or 'its model'} to "
                                       f"{d.get('to_model')}: {_line(d.get('reason'), 120)}", "warn")
        if kind == "task.long_review":
            return step("coordinator", f"Sent it anyway, no other model has room: {_line(d.get('reason'), 200)}", "warn")
        if kind == "run.stage" and d.get("stage") in ("BLOCKED", "REACH"):
            blocked = d["stage"] == "BLOCKED"
            return step("coordinator", "The run is BLOCKED" if blocked else "The run is finished",
                        "fail" if blocked else "ok")
        if kind == "review.accepted":
            return step("you", f"Accepted the work although the {role} blocked it: {_line(d.get('reason'))}", "warn")
        if kind == "run.fix":
            return step("you", f"Started this run to correct run {str(d.get('fixes'))[:8]}")
        if kind == "run.unblocked":
            note = _line(d.get("note"), 120)
            return step("you", "Unblocked the run" + (f": {note}" if note else ""), "info")
        if kind == "run.pc_released":
            return step("coordinator", f"Let the run move off {d.get('node_id')}, which was unusable")
        if kind in ("run.removed", "run.restored"):
            return step("you", f"{kind.split('.')[1].capitalize()} the run")
        if kind == "action.opened":
            return step("coordinator", f"Needs you: {ITEMS.get(d.get('trigger'), d.get('trigger'))}", "warn")
        return None  # Uploads, other stages and the rest add detail but no story.


def _events(conn, run_id: str):
    return conn.execute(
        "SELECT ts, type, data FROM events WHERE json_extract(data, '$.run_id') = ? "
        "OR json_extract(data, '$.task_id') IN (SELECT task_id FROM tasks WHERE run_id = ?) "
        "ORDER BY id", (run_id, run_id)).fetchall()


def _usage(conn, run_id: str, teller: _Teller) -> list[Usage]:
    rows = conn.execute("SELECT * FROM token_usage WHERE run_id = ? ORDER BY usage_id", (run_id,))
    out = []
    for r in rows:
        secs, made = r["duration_seconds"], r["output_tokens"]
        out.append(Usage(task_id=r["task_id"], role=teller.tasks.get(r["task_id"], {}).get("role"),
                         attempt=r["attempt"], who=teller.who(r["node_id"], r["task_id"]), model=r["model"],
                         input_tokens=r["input_tokens"], output_tokens=made, seconds=secs,
                         tokens_per_sec=round(made / secs, 1) if made and secs else None))
    return out


def _headline(run, tasks: dict, steps: list[Step], teller: _Teller) -> tuple[str, str, Step | None]:
    stage, total = run["stage"], len(tasks)
    done = sum(t["status"] == "done" for t in tasks.values())
    if run["removed_at"]:
        return "Removed: this run is stopped and hidden.", "Restore it to carry on.", None
    if stage == "REACH":
        over = sum(t["status"] == "done" and t["verdict"] == "BLOCK" for t in tasks.values())
        note = f" You accepted {over} that a reviewer had blocked." if over else ""
        return f"Finished: all {total} step(s) are done.{note}", "", None
    if stage == "BLOCKED":
        bad = [s for s in reversed(steps) if s.tone == "fail" and s.task_id]
        # An accepted review also failed once, but it is not what holds the run now.
        cause = next((s for s in bad if tasks.get(s.task_id, {}).get("status") == "failed"), bad[0] if bad else None)
        if cause is None:
            return "Stopped: the run is BLOCKED.", "Check the Alerts tab, then Unblock.", None
        where = f"attempt {cause.attempt} on {cause.who}" if cause.attempt else f"on {cause.who}"
        return (f"Stopped at the {cause.role} step ({where}): {cause.detail or cause.what}",
                "Fix the cause, then Unblock the run (you can add retries).", cause)
    busy = [t for t in tasks.values() if t["status"] == "leased"]
    if busy:
        t = busy[0]
        return (f"Working: {teller.who(t['claimed_by'], t['task_id'])} is on the {t['role'] or 'task'} step "
                f"({t['stage']}), {done} of {total} done.", "", None)
    if any(t["status"] == "queued" for t in tasks.values()):
        return (f"Waiting: {done} of {total} done, the next step is queued for a PC or model.",
                "If it waits long, run python -m coordinator.setup_check --run " + run["run_id"], None)
    return f"{done} of {total} step(s) done.", "", None


def tell(conn, run_id: str) -> RunStory:
    run = db.run_row(conn, run_id)
    teller = _Teller(conn, run_id)
    steps = [s for row in _events(conn, run_id)
             if (s := teller.tell(row["ts"], row["type"], json.loads(row["data"]))) is not None]
    headline, next_step, stopped = _headline(run, teller.tasks, steps, teller)
    if stopped and any(b.task_id == stopped.task_id for b in overrides.blocked(
            conn, run, [leases.to_task(row) for row in db.task_rows_for_run(conn, run_id)])):
        next_step = "Read the review. Accept anyway overrules it; Unblock only asks the reviewer again."
    return RunStory(run_id=run_id, topic=run["topic"], stage=run["stage"], status=run["status"],
                    headline=headline, next_step=next_step, stopped_at=stopped,
                    steps=steps[-MAX_STEPS:], usage=_usage(conn, run_id, teller),
                    truncated=len(steps) > MAX_STEPS)


def as_text(story: RunStory, clock) -> list[str]:
    """Plain lines for a terminal. clock(ts) formats a time."""
    marks = {"ok": "+", "info": " ", "warn": "!", "fail": "x"}
    lines = [story.headline] + ([f"Next: {story.next_step}"] if story.next_step else []) + [""]
    lines += [f"{clock(s.at)}  {marks[s.tone]} {s.who}: {s.what}" for s in story.steps]
    if story.usage:
        lines += ["", "Model calls:"]
        lines += [f"  {u.role or 'task'} attempt {u.attempt} on {u.who} ({u.model or '?'}): "
                  f"{u.input_tokens or '?'} in, {u.output_tokens or '?'} out"
                  + (f", {u.tokens_per_sec} tok/s" if u.tokens_per_sec else "") for u in story.usage]
    return lines
