"""Schematic replies written by Ollama on the PC.

The reply becomes an ordinary local task (role `planner`, no run), so claiming, leases, the
compute switch and the planner pool apply unchanged. The worker sends the text to
POST /tasks/{id}/reply, which ends the task and the message together. If the PC cannot
answer, the message goes back to schematic_planner.py, which tries the next list entry.
Functions take a connection inside Database.transaction().
"""

import json

from . import hierarchy, leases, repo_looks, schematic_replies, sources, usage
from .db import add_event
from .errors import LeaseError
from .models import Stage, Task, TaskStatus, Verdict
from .providers import ProviderConflict
from .role_models import LOCAL

ROLE = "planner"  # Critiques too: one role to approve and one pool.


def check(conn) -> None:
    if not hierarchy._worker_ready(conn, ROLE):
        raise ProviderConflict("no PC is online, switched on and approved for the planner role")


def queue(conn, message, prompt: str, choice: dict, fallbacks: list[dict]) -> None:
    payload = {"prompt": prompt}
    if choice.get("model"):
        payload["model"] = choice["model"]
    task = leases.create_task(conn, "schematic reply", payload, role=ROLE,
                              preferred_backend=LOCAL)
    conn.execute("UPDATE schematic_messages SET task_id = ?, fallbacks = ? WHERE message_id = ?",
                 (task.task_id, json.dumps(fallbacks), message["message_id"]))


def _message(conn, task_id: str):
    return conn.execute("SELECT * FROM schematic_messages WHERE task_id = ? "
                        "AND status = 'pending' AND NOT EXISTS (SELECT 1 FROM repo_looks k WHERE k.task_id = ?)",
                        (task_id, task_id)).fetchone()


def is_reply(conn, task: Task | None) -> bool:
    return task is not None and _message(conn, task.task_id) is not None


def _give_up(conn, message, task: Task, reason: str) -> None:
    """End the task if it is still open, and let the planner loop try the next entry."""
    if task.status in (TaskStatus.QUEUED, TaskStatus.LEASED):
        leases.finish(conn, task.task_id, TaskStatus.FAILED)
        add_event(conn, "task.failed", task_id=task.task_id, reason=reason[:200])
    choice = {"provider_id": LOCAL, "model": task.payload.get("model")}
    passed = [*schematic_replies.tried(message), schematic_replies.fallback(choice, reason)]
    conn.execute("UPDATE schematic_messages SET task_id = NULL, started_at = NULL, "
                 "fallbacks = ? WHERE message_id = ?",
                 (json.dumps(passed), message["message_id"]))


def failed(conn, task: Task, reason: str) -> bool:
    """The worker could not run the model. False if the task is not a schematic reply."""
    message = _message(conn, task.task_id)
    if message is not None:
        _give_up(conn, message, task, reason or "the PC could not run the model")
    return message is not None


def sweep(conn) -> None:
    """Move on from replies the PC will not deliver, so a session never waits for ever."""
    leases.expire_stale(conn)
    repo_looks.sweep(conn)
    for message in conn.execute("SELECT * FROM schematic_messages WHERE status = 'pending' "
                                "AND task_id IS NOT NULL AND task_id NOT IN (SELECT task_id FROM repo_looks)").fetchall():
        task = leases.get_task(conn, message["task_id"])
        if task.status in (TaskStatus.DONE, TaskStatus.FAILED):
            _give_up(conn, message, task, "the worker sent no reply; it may need an update")
        elif task.status == TaskStatus.QUEUED and not hierarchy._worker_ready(conn, ROLE):
            _give_up(conn, message, task, "the PC went offline or was switched off")


def _spent(conn, task: Task) -> usage.Usage | None:
    row = conn.execute("SELECT input_tokens, output_tokens FROM token_usage WHERE task_id = ? "
                       "AND attempt = ?", (task.task_id, task.attempt)).fetchone()
    return usage.Usage(**dict(row)) if row else None


def reply(conn, task_id: str, node_id: str, lease_id: str, text: str, model: str,
          truncated: bool) -> Task:
    """Store the PC's answer and end its task, in one transaction."""
    leases.require_running(conn, task_id, node_id, lease_id)
    task, message = leases.get_task(conn, task_id), _message(conn, task_id)
    if message is None:
        raise LeaseError("this task does not answer a schematic")
    problem = schematic_replies.unusable(message["mode"], text, truncated)
    if problem:
        _give_up(conn, message, task, problem)
        return leases.get_task(conn, task_id)
    looked = repo_looks.take(conn, message, text, sources.rows(conn, message["session_id"]), False,
                             schematic_replies.tried(message))
    if not looked:
        schematic_replies.finish(
            conn, message, text, "done", "",
            {"provider_id": LOCAL, "model": model, "node_id": node_id}, _spent(conn, task),
            schematic_replies.tried(message))
    conn.execute("UPDATE tasks SET stage = ?, verdict = ? WHERE task_id = ?",
                 (Stage.REACH, Verdict.PASS, task_id))
    leases.finish(conn, task_id, TaskStatus.DONE)
    add_event(conn, "task.done", task_id=task_id, node_id=node_id)
    return leases.get_task(conn, task_id)
