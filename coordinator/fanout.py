"""Loop Schema hand-off: store it, hold it for approval, then fan the sub-loops out.

The schema is kept on the run as the reserved spec key `loop_schema`
({schema, status: pending|approved|rejected, decided_at}). While it is pending, an open
`schema_needs_approval` action item (ref = run_id) is the visible "needs you", and no
task exists. Approval creates one developer task per sub-loop, in dependency order; a task
with `payload.depends_on` is not claimable until every task of those sub-loops is done
(`db.REVIEW_WAITS`). `chain.on_done` then queues each sub-loop's reviewers. Rejection
creates nothing and does not BLOCK the run: a revised schema may be submitted.
"""

import json
import time

from . import actions, db, leases
from .loop_schema import LoopSchema, Trigger

KEY = "loop_schema"
HIDDEN_FROM_TASKS = ("orchestration", KEY)


def _spec(run) -> dict:
    return json.loads(run["spec"])


def _save(conn, run_id: str, spec: dict) -> None:
    conn.execute("UPDATE runs SET spec = ?, updated_at = ? WHERE run_id = ?",
                 (json.dumps(spec), time.time(), run_id))


def _run(conn, run_id: str):
    run = db.run_row(conn, run_id)
    if run is None:
        raise leases.NotFound("unknown run")
    return run


def stored(conn, run_id: str) -> dict | None:
    """The held {schema, status, decided_at}, or None if no schema was submitted."""
    return _spec(_run(conn, run_id)).get(KEY)


def status(conn, run_id: str) -> str | None:
    held = stored(conn, run_id)
    return held["status"] if held else None


def _order(schema: LoopSchema) -> list:
    """Sub-loops with dependencies first (the schema is already known to be acyclic)."""
    left, done, ordered = list(schema.sub_loops), set(), []
    while left:
        ready = [s for s in left if set(s.depends_on) <= done]
        ordered += ready
        done |= {s.sub_loop_id for s in ready}
        left = [s for s in left if s not in ready]
    return ordered


def _fan_out(conn, run, spec: dict, schema: LoopSchema, master_key: str | None) -> None:
    base = {k: v for k, v in spec.items() if k not in HIDDEN_FROM_TASKS}
    for sub in _order(schema):
        payload = {**base, "prompt": f"{run['topic']}\n\nSub-loop {sub.sub_loop_id}: {sub.goal}",
                   "goal": sub.goal, "sub_loop_id": sub.sub_loop_id,
                   "chain_roles": list(sub.roles)}
        if sub.depends_on:
            payload["depends_on"] = list(sub.depends_on)
        # Each task inherits the run's provider; nothing here picks or falls back to another.
        leases.create_task(conn, f"{sub.sub_loop_id}: {sub.goal}"[:200], payload,
                           run_id=run["run_id"], role="developer", master_key=master_key)


def _decide(conn, run_id: str, spec: dict, new: str) -> None:
    spec[KEY] = {**spec[KEY], "status": new, "decided_at": time.time()}
    _save(conn, run_id, spec)
    actions.resolve_where(conn, Trigger.SCHEMA_APPROVAL, run_id, run_id)


def submit(conn, run_id: str, schema: LoopSchema, master_key: str | None) -> str:
    run = _run(conn, run_id)
    if schema.run_id != run_id:
        raise leases.LeaseError("loop schema run_id does not match the run")
    if run["repo_id"] and any(len(s.depends_on) > 1 for s in schema.sub_loops):
        raise leases.LeaseError("in a repo run a sub-loop can depend on only one other; "
                                "nothing merges their branches yet")
    spec = _spec(run)
    if spec.get(KEY, {}).get("status") in ("pending", "approved"):
        raise leases.LeaseError("run already has a pending or approved loop schema")
    if db.task_rows_for_run(conn, run_id):
        raise leases.LeaseError("run already has tasks; submit the schema before fan-out")
    spec[KEY] = {"schema": schema.model_dump(mode="json"), "status": "pending",
                 "decided_at": None}
    spec.setdefault("orchestration", {"chain_reviews": True, "role_routing": {}})
    _save(conn, run_id, spec)
    db.add_event(conn, "loop_schema.submitted", run_id=run_id,
                 requires_approval=schema.requires_approval, sub_loops=len(schema.sub_loops))
    if schema.requires_approval:
        actions.open_item(conn, Trigger.SCHEMA_APPROVAL, run_id, run_id,
                          f"{len(schema.sub_loops)} sub-loop(s) await approval")
        return "pending"
    _decide(conn, run_id, spec, "approved")
    _fan_out(conn, run, spec, schema, master_key)
    return "approved"


def _pending(conn, run_id: str):
    run = _run(conn, run_id)
    spec = _spec(run)
    if spec.get(KEY, {}).get("status") != "pending":
        raise leases.LeaseError("no loop schema is waiting for approval")
    return run, spec, LoopSchema(**spec[KEY]["schema"])


def approve(conn, run_id: str, master_key: str | None) -> str:
    run, spec, schema = _pending(conn, run_id)
    _decide(conn, run_id, spec, "approved")
    _fan_out(conn, run, spec, schema, master_key)  # A bad route raises: nothing is kept.
    db.add_event(conn, "loop_schema.approved", run_id=run_id)
    return "approved"


def reject(conn, run_id: str, note: str = "") -> str:
    _, spec, _schema = _pending(conn, run_id)
    _decide(conn, run_id, spec, "rejected")
    db.add_event(conn, "loop_schema.rejected", run_id=run_id, note=note)
    return "rejected"
