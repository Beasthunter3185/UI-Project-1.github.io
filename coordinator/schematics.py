"""Schematic sessions: storage and state changes. Generation is in schematic_planner.py,
hand-off in handoff.py, the plans' own list (archive, copy, versions) in plan_library.py.

open -> frozen -> handed_off, and archived from any of them and back. Freezing and handing off create no
task, lease or worktree: the run holds the plan as a loop schema that still needs approval.
Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid

from . import db, fanout, repo_looks, runtime_keys, scope_overlap, sources
from .errors import LeaseError, NotFound
from .providers import ProviderConflict
from .schematic_models import (Draft, DraftVersion, Frozen, Message, Session,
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
    now, session_id = time.time(), uuid.uuid4().hex
    db._insert(conn, "schematic_sessions", {
        "session_id": session_id, "title": scrub(body.title), "repo_id": None,
        "allow_cloud": body.allow_cloud, "created_at": now, "updated_at": now})
    if body.repo_id is not None:
        sources.add(conn, session_id, body.repo_id, None, body.allow_cloud)
    return get(conn, session_id)


def list_all(conn, limit: int, archived: bool | None = None) -> list[Session]:
    rows = conn.execute("SELECT session_id FROM schematic_sessions WHERE ? IS NULL OR "
                        "(status = 'archived') = ? ORDER BY updated_at DESC LIMIT ?",
                        (archived, archived, limit)).fetchall()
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
    return [Message(**dict(r), looked=repo_looks.summary(conn, r["message_id"])) for r in reversed(rows)]


def detail(conn, session_id: str) -> SessionDetail:
    session = get(conn, session_id)
    latest = draft(conn, session_id, session.latest_version)
    return SessionDetail(
        **session.model_dump(), messages=messages(conn, session_id), draft=latest,
        sources=sources.describe(conn, session_id),
        file_marks=sources.marks(conn, latest.draft.parts, sources.rows(conn, session_id))
        if latest else {})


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
    found = sources.rows(conn, session_id)
    problem = sources.problem(plan.parts, found)
    if problem:
        raise LeaseError(problem)
    _set(conn, session_id, status="frozen", frozen_version=version)
    sources.refresh(conn, session_id)  # So the runs start from the newest commit (handoff._base).
    db.add_event(conn, "schematic.frozen", session_id=session_id, version=version)
    specs = [TaskSpec(sub_loop_id=p.id, roles=p.roles, depends_on=p.depends_on, checks=p.checks, fixes_bug=p.fixes_bug,
                      **fanout.task_spec(session.title, p.sub_loop())) for p in plan.parts]
    return Frozen(**get(conn, session_id).model_dump(), task_specs=specs,
                  warnings=scope_overlap.warnings([p.sub_loop() for p in plan.parts])
                  if found else [])


def reopen(conn, session_id: str) -> Session:
    """Back to editing: a frozen plan, or one that was rejected after hand-off."""
    from .handoff import reopen_problem  # Imported here: handoff uses this module.
    problem = reopen_problem(conn, get(conn, session_id))
    if problem:
        raise LeaseError(problem)
    conn.execute("UPDATE schematic_sources SET run_id = NULL WHERE session_id = ?", (session_id,))
    _set(conn, session_id, status="open", frozen_version=None)
    return get(conn, session_id)

