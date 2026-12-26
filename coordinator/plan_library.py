"""The plans as a list: rename, copy, archive, restore, and the versions of each.

None of it can start work, approve a plan or let a cloud model read a chat.
Functions take a connection inside Database.transaction().
"""

import json

from . import db, fanout, schematics, sources
from .errors import LeaseError
from .schematic_models import Session, SessionCreate, VersionLine

COPY = "Copy of "


def versions(conn, session_id: str) -> list[VersionLine]:
    """Newest first."""
    schematics.get(conn, session_id)
    found = []
    for row in conn.execute("SELECT version, author, created_at, document FROM schematic_drafts "
                            "WHERE session_id = ? ORDER BY version DESC", (session_id,)):
        plan = json.loads(row["document"])
        found.append(VersionLine(version=row["version"], author=row["author"], created_at=row["created_at"],
                                 summary=plan.get("summary", "")[:200], parts=len(plan["parts"])))
    return found


def rename(conn, session_id: str, title: str) -> Session:
    """Only while it is being edited: the title is part of what the agents are told."""
    session = schematics.get(conn, session_id)
    if session.status != "open":
        raise LeaseError("only a plan that is being edited can be renamed, because the agents are told its title")
    schematics._set(conn, session_id, title=schematics.scrub(title))
    return schematics.get(conn, session_id)


def copy(conn, session_id: str) -> Session:
    old = schematics.get(conn, session_id)
    title = old.title if old.title.startswith(COPY) else COPY + old.title
    new = schematics.create(conn, SessionCreate(title=title[:200]))
    for source in sources.rows(conn, session_id):
        # Permission for cloud models was given for the other chat, so it is not carried over.
        sources.add(conn, new.session_id, source["repo_id"], source["base_ref"], allow_cloud=False)
    if old.latest_version:
        plan = schematics.draft(conn, session_id, old.latest_version).draft
        schematics.save_draft(conn, new.session_id, 0, plan, "operator")
    return schematics.get(conn, new.session_id)


def archive(conn, session_id: str) -> Session:
    session = schematics.get(conn, session_id)
    if session.status == "archived":
        return session
    if schematics._pending(conn, session_id):
        raise LeaseError("a reply is still being generated")
    schematics._set(conn, session_id, status="archived", archived_from=session.status)
    return schematics.get(conn, session_id)


def _before(conn, session: Session) -> str:
    """The status of a plan that was archived before version 24 remembered it. Its run_id may be
    that of an earlier, rejected hand-off, so it does not prove that the plan was handed off."""
    if session.frozen_version is None:
        return "open"
    if session.run_id is None:
        return "frozen"
    found = sources.rows(conn, session.session_id)
    now = (session.run_id in {r["run_id"] for r in found} if found
           else fanout.status(conn, session.run_id) != "rejected")
    return "handed_off" if now else "frozen"


def restore(conn, session_id: str) -> Session:
    """Back to where it was. Its runs were never touched, so nothing starts or stops."""
    session = schematics.get(conn, session_id)
    if session.status != "archived":
        raise LeaseError("this plan is not archived")
    known = conn.execute("SELECT archived_from FROM schematic_sessions WHERE session_id = ?",
                         (session_id,)).fetchone()[0]
    schematics._set(conn, session_id, status=known or _before(conn, session), archived_from=None)
    db.add_event(conn, "schematic.restored", session_id=session_id)
    return schematics.get(conn, session_id)
