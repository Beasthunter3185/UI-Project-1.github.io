"""The repos a schematic is about. Each one becomes its own run at hand-off (handoff.py).

Functions take a connection inside Database.transaction().
"""

import time

from . import combine, db, fanout, repo_listing, repos, scope_overlap
from .errors import LeaseError, NotFound
from .schematic_models import Part, Source


def rows(conn, session_id: str) -> list:
    return conn.execute(
        "SELECT s.*, r.name, r.default_branch, r.allow_cloud_review FROM schematic_sources s "
        "JOIN repos r USING (repo_id) WHERE session_id = ? ORDER BY s.created_at, r.name",
        (session_id,)).fetchall()


def describe(conn, session_id: str) -> list[Source]:
    return [Source(**dict(r), run_status=fanout.status(conn, r["run_id"]) if r["run_id"] else None,
                   listing=repo_listing.latest(conn, r["repo_id"], repo_listing.ref_of(r)))
            for r in rows(conn, session_id)]


def add(conn, session_id: str, repo_id: str, base_ref: str | None, allow_cloud: bool) -> None:
    repos.row(conn, repo_id)
    if any(r["repo_id"] == repo_id for r in rows(conn, session_id)):
        raise LeaseError("the plan already has this repo")
    db._insert(conn, "schematic_sources", {
        "session_id": session_id, "repo_id": repo_id, "base_ref": base_ref,
        "allow_cloud": allow_cloud, "created_at": time.time()})
    # The first one is also the session's repo_id, which older dashboards read.
    conn.execute("UPDATE schematic_sessions SET repo_id = IFNULL(repo_id, ?) WHERE session_id = ?",
                 (repo_id, session_id))
    refresh(conn, session_id, repo_id)


def refresh(conn, session_id: str, only: str | None = None) -> None:
    """Ask for the file names of the newest commits, as Read files does. Waits for no PC."""
    for source in rows(conn, session_id):
        if only in (None, source["repo_id"]):
            repo_listing.request(conn, source["repo_id"], repo_listing.ref_of(source))


def one(conn, session_id: str, repo_id: str):
    found = next((r for r in rows(conn, session_id) if r["repo_id"] == repo_id), None)
    if found is None:
        raise NotFound("the plan does not have this repo")
    return found


def set_base(conn, session_id: str, repo_id: str, base_ref: str | None) -> None:
    one(conn, session_id, repo_id)
    conn.execute("UPDATE schematic_sources SET base_ref = ? WHERE session_id = ? AND repo_id = ?",
                 (base_ref, session_id, repo_id))
    refresh(conn, session_id, repo_id)


def private(found: list) -> list[str]:
    """Names of the repos whose chat may not leave the PC. One is enough to keep it all there."""
    return [r["name"] for r in found if not (r["allow_cloud"] or r["allow_cloud_review"])]


def of_part(part: Part, found: list):
    """The part's repo row. With only one repo a part need not name it."""
    if part.source is None:
        return found[0] if len(found) == 1 else None
    return next((r for r in found if r["name"] == part.source), None)


def groups(parts: list[Part], found: list) -> list[tuple]:
    """[(source row or None, its parts)], in the order of the sources. Unused ones are left out."""
    if not found:
        return [(None, parts)]
    split = [(r, [p for p in parts if of_part(p, found) is r]) for r in found]
    return [(r, own) for r, own in split if own]


def problem(parts: list[Part], found: list) -> str | None:
    """Why the parts cannot be shared out over the repos, or None."""
    home = {}
    for part in parts:
        source = of_part(part, found)
        if part.source and source is None:
            return f"part {part.id} names the repo {part.source}, which this plan does not have"
        if found and source is None:
            return f"part {part.id} does not say which repo it is for"
        home[part.id] = source and source["repo_id"]
    if not found:
        return None
    for part in parts:
        if part.id == combine.PART:
            return f"'{combine.PART}' is the name of the step that puts the parts together; rename this part"
        if any(home[d] != home[part.id] for d in part.depends_on):
            return (f"part {part.id} waits for a part in another repo; approve the runs one after "
                    "the other instead")
    return next((clash for _, own in groups(parts, found)
                 if (clash := scope_overlap.conflict([p.sub_loop() for p in own]))), None)


def marks(conn, parts: list[Part], found: list) -> dict[str, dict[str, str]]:
    """Per part and listed file: exists, new or unknown. Empty without a repo."""
    listed = {r["repo_id"]: repo_listing.names(conn, r["repo_id"], repo_listing.ref_of(r))
              for r in found}
    return {p.id: {path: repo_listing.mark(listed[r["repo_id"]], path) for path in p.files}
            for p in parts if (r := of_part(p, found)) is not None and p.files}
