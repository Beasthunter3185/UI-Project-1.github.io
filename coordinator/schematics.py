"""Schematic sessions: storage and state changes. Generation is in schematic_planner.py.

open -> frozen -> handed_off, and archived from any of them. Freezing and handing off create no
task, lease or worktree: the run holds the plan as a loop schema that still needs approval.
Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid

from . import app_config, db, fanout, repos, runtime_keys, scope_overlap
from .errors import LeaseError, NotFound
from .gate_models import CheckSpec, StopHookPolicy
from .models import RunCreate
from .providers import ProviderConflict
from .schematic_models import (Draft, DraftVersion, Frozen, HandOff, Message, Session,
                               SessionCreate, SessionDetail, TaskSpec)

MESSAGE_LIMIT = 200  # Newest messages returned with a session.


def scrub(value):
    """The same JSON value with known keys and tokens removed from every string."""
    if isinstance(value, str):
        return runtime_keys.redact(value)
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return {k: scrub(v) for k, v in value.items()} if isinstance(value, dict) else value


def _row(conn, session_id: str):
    found = conn.execute(
        "SELECT s.*, (SELECT IFNULL(MAX(version), 0) FROM schematic_drafts d "
        "WHERE d.session_id = s.session_id) AS latest_version "
        "FROM schematic_sessions s WHERE session_id = ?", (session_id,)).fetchone()
    if found is None:
        raise NotFound("unknown schematic")
    return found


def get(conn, session_id: str) -> Session:
    return Session(**dict(_row(conn, session_id)))


def _require(conn, session_id: str, status: str) -> Session:
    session = get(conn, session_id)
    if session.status != status:
        raise LeaseError(f"schematic is {session.status}, not {status}")
    return session


def _set(conn, session_id: str, **values) -> None:
    values["updated_at"] = time.time()
    conn.execute(f"UPDATE schematic_sessions SET {', '.join(f'{k} = ?' for k in values)} "
                 "WHERE session_id = ?", (*values.values(), session_id))


def create(conn, body: SessionCreate) -> Session:
    if body.repo_id is not None:
        repos.row(conn, body.repo_id)
    now, session_id = time.time(), uuid.uuid4().hex
    db._insert(conn, "schematic_sessions", {
        "session_id": session_id, "title": scrub(body.title), "repo_id": body.repo_id,
        "allow_cloud": body.allow_cloud, "created_at": now, "updated_at": now})
    return get(conn, session_id)


def list_all(conn, limit: int) -> list[Session]:
    rows = conn.execute("SELECT session_id FROM schematic_sessions ORDER BY updated_at DESC "
                        "LIMIT ?", (limit,)).fetchall()
    return [get(conn, r["session_id"]) for r in rows]


def draft(conn, session_id: str, version: int) -> DraftVersion | None:
    row = conn.execute("SELECT * FROM schematic_drafts WHERE session_id = ? AND version = ?",
                       (session_id, version)).fetchone()
    return row and DraftVersion(version=row["version"], author=row["author"],
                                message_id=row["message_id"],
                                created_at=row["created_at"],
                                draft=Draft(**json.loads(row["document"])))


def messages(conn, session_id: str, limit: int = MESSAGE_LIMIT) -> list[Message]:
    rows = conn.execute("SELECT m.*, (SELECT version FROM schematic_drafts d WHERE "
                        "d.session_id = m.session_id AND d.message_id = m.message_id) "
                        "AS draft_version FROM schematic_messages m WHERE session_id = ? "
                        "ORDER BY message_id DESC LIMIT ?", (session_id, limit)).fetchall()
    return [Message(**dict(r)) for r in reversed(rows)]


def detail(conn, session_id: str) -> SessionDetail:
    session = get(conn, session_id)
    return SessionDetail(**session.model_dump(), messages=messages(conn, session_id),
                         draft=draft(conn, session_id, session.latest_version))


def _pending(conn, session_id: str) -> bool:
    return conn.execute("SELECT 1 FROM schematic_messages WHERE session_id = ? "
                        "AND status = 'pending'", (session_id,)).fetchone() is not None


def add_message(conn, session_id: str, content: str) -> Message:
    _require(conn, session_id, "open")
    now = time.time()
    db._insert(conn, "schematic_messages", {
        "session_id": session_id, "role": "user", "content": scrub(content),
        "created_at": now, "finished_at": now})
    _set(conn, session_id)
    return messages(conn, session_id, 1)[0]


def save_draft(conn, session_id: str, base_version: int, new: Draft, author: str,
               message_id: int | None = None) -> DraftVersion:
    session = _require(conn, session_id, "open")
    if base_version != session.latest_version:
        raise LeaseError(f"the draft is now version {session.latest_version}; "
                         "reload it before saving")
    try:
        clean = Draft(**scrub(new.model_dump(mode="json")))
    except ValueError:  # Removing the secret broke an id, say. Never quote it.
        raise ProviderConflict("the draft holds something that looks like a key") from None
    db._insert(conn, "schematic_drafts", {
        "session_id": session_id, "version": base_version + 1, "author": author,
        "message_id": message_id,
        "document": json.dumps(clean.model_dump(mode="json", exclude_none=True)),
        "created_at": time.time()})
    _set(conn, session_id)
    return draft(conn, session_id, base_version + 1)


def freeze(conn, session_id: str, version: int, accept_open_questions: bool) -> Frozen:
    session = _require(conn, session_id, "open")
    if _pending(conn, session_id):
        raise LeaseError("a reply is still being generated")
    if version != session.latest_version:
        raise LeaseError(f"the draft is now version {session.latest_version}; review it first")
    plan = draft(conn, session_id, version).draft
    if plan.open_questions and not accept_open_questions:
        raise LeaseError(f"{len(plan.open_questions)} question(s) are still open")
    if session.repo_id and any(len(p.depends_on) > 1 for p in plan.parts):
        raise LeaseError("in a repo a part can depend on only one other; "
                         "nothing merges their branches yet")
    subs = [p.sub_loop() for p in plan.parts] if session.repo_id else []
    clash = scope_overlap.conflict(subs)
    if clash:
        raise LeaseError(clash)
    _set(conn, session_id, status="frozen", frozen_version=version)
    db.add_event(conn, "schematic.frozen", session_id=session_id, version=version)
    specs = [TaskSpec(sub_loop_id=p.id, roles=p.roles, depends_on=p.depends_on, checks=p.checks,
                      **fanout.task_spec(session.title, p.sub_loop())) for p in plan.parts]
    return Frozen(**get(conn, session_id).model_dump(), task_specs=specs,
                  warnings=scope_overlap.warnings(subs))


def reopen(conn, session_id: str) -> Session:
    """Back to editing: a frozen plan, or one that was rejected after hand-off."""
    session = get(conn, session_id)
    rejected = (session.status == "handed_off"
                and fanout.status(conn, session.run_id) == "rejected")
    if session.status != "frozen" and not rejected:
        raise LeaseError("only a frozen plan, or one that was rejected, can be reopened")
    _set(conn, session_id, status="open", frozen_version=None)
    return get(conn, session_id)


def archive(conn, session_id: str) -> Session:
    get(conn, session_id)
    if _pending(conn, session_id):
        raise LeaseError("a reply is still being generated")
    _set(conn, session_id, status="archived")
    return get(conn, session_id)


def _policy(conn, plan: Draft, body: HandOff) -> StopHookPolicy:
    if body.stop_hook_policy is not None:
        return body.stop_hook_policy
    settings = app_config.load(conn)
    proposed = [n for n in app_config.CHECK_NAMES if any(n in p.checks for p in plan.parts)]
    names = proposed or settings.default_checks
    if not names:
        raise ProviderConflict("no checks: propose some in the plan, save default_checks, "
                               "or send a stop_hook_policy")
    return StopHookPolicy(checks=[CheckSpec(name=n) for n in names])


def run_request(conn, session_id: str, body: HandOff) -> RunCreate:
    """The run a frozen plan becomes. It has no first task: the plan waits for approval."""
    session = _require(conn, session_id, "frozen")
    extra = {}
    if session.repo_id:
        plan = draft(conn, session_id, session.frozen_version).draft
        extra = {"repo_id": session.repo_id, "base_ref": body.base_ref,
                 "max_rounds": body.max_rounds, "stop_hook_policy": _policy(conn, plan, body)}
    elif body.base_ref or body.max_rounds or body.stop_hook_policy:
        raise ProviderConflict("base_ref, max_rounds and stop_hook_policy need a repo session")
    return RunCreate(topic=session.title, auto_fan_out=False, max_retries=body.max_retries,
                     role_models=body.role_models, **extra)


def attach(conn, session_id: str, run, master_key: str | None) -> str:
    """In the transaction that creates the run: give it the plan and close the session."""
    session = _require(conn, session_id, "frozen")  # Again: another hand-off may have won.
    plan = draft(conn, session_id, session.frozen_version).draft
    status = fanout.submit(conn, run.run_id, plan.loop_schema(run.run_id), master_key)
    _set(conn, session_id, status="handed_off", run_id=run.run_id)
    db.add_event(conn, "schematic.handed_off", session_id=session_id, run_id=run.run_id)
    return status
