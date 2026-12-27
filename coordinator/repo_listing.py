"""File names of a repo at one commit, and its AGENTS.md, read by a worker that has the repo.

The request is an ordinary local task without a run or a role, bound to the repo, so claiming,
leases and the compute switch apply. Only a worker that says it can list files gets it
(repos.CLAIMABLE); it answers POST /tasks/{id}/listing. Of the contents only AGENTS.md is read (project_rules.py).
Functions take a connection inside Database.transaction().
"""

import json
import time

from pydantic import BaseModel, TypeAdapter, ValidationError

from . import leases, project_rules, repos, runtime_keys
from .db import add_event
from .errors import LeaseError
from .models import ListingJob, Stage, Task, TaskStatus, Verdict
from .names import RelativeFile
from .role_models import LOCAL

KEEP = 3  # Finished listings kept per repo and ref.
_PATH = TypeAdapter(RelativeFile)


class Listing(BaseModel):
    """What the dashboard shows. The names themselves stay in the database."""

    status: str
    ref: str
    reason: str = ""
    sha: str | None = None
    total: int = 0
    complete: bool = False
    node_id: str | None = None
    created_at: float
    finished_at: float | None = None


def ref_of(source) -> str:
    return source["base_ref"] or source["default_branch"]


def _find(conn, repo_id: str, ref: str, where: str = ""):
    return conn.execute(f"SELECT * FROM repo_listings WHERE repo_id = ? AND ref = ? {where} "
                        "ORDER BY listing_id DESC LIMIT 1", (repo_id, ref)).fetchone()


def latest(conn, repo_id: str, ref: str) -> Listing | None:
    """The newest request, whatever became of it."""
    row = _find(conn, repo_id, ref)
    return row and Listing(**{**dict(row), "complete": len(json.loads(row["paths"])) == row["total"]})


def _names(row) -> dict | None:
    if row is None:
        return None
    paths = json.loads(row["paths"])
    return {"sha": row["sha"], "paths": paths, "complete": len(paths) == row["total"],
            "total": row["total"], "finished_at": row["finished_at"], "rules": row["rules"]}


def names(conn, repo_id: str, ref: str) -> dict | None:
    """sha, paths, total and complete of the newest finished listing."""
    return _names(_find(conn, repo_id, ref, "AND status = 'done'"))


def names_at(conn, repo_id: str, sha: str | None) -> dict | None:
    return _names(conn.execute("SELECT * FROM repo_listings WHERE repo_id = ? AND sha = ? "
                               "ORDER BY listing_id DESC LIMIT 1", (repo_id, sha)).fetchone())


def mark(found: dict | None, path: str) -> str:
    """exists, new, or unknown when there is no listing or it was cut off before this path."""
    if found is None:
        return "unknown"
    return "exists" if path in found["paths"] else "new" if found["complete"] else "unknown"


def request(conn, repo_id: str, ref: str) -> Listing:
    leases.expire_stale(conn)
    if _find(conn, repo_id, ref, "AND status = 'pending'") is None:
        task = leases.create_task(conn, "list file names", {"prompt": ""}, preferred_backend=LOCAL)
        conn.execute("UPDATE tasks SET repo_id = ? WHERE task_id = ?", (repo_id, task.task_id))
        conn.execute("INSERT INTO repo_listings (repo_id, ref, task_id, created_at) "
                     "VALUES (?, ?, ?, ?)", (repo_id, ref, task.task_id, time.time()))
    return latest(conn, repo_id, ref)


def _pending(conn, task_id: str):
    return conn.execute("SELECT * FROM repo_listings WHERE task_id = ? AND status = 'pending'",
                        (task_id,)).fetchone()


def job(conn, task: Task | None) -> ListingJob | None:
    """The claim reply's listing part, if that is what the task is."""
    row = _pending(conn, task.task_id) if task else None
    return row and ListingJob(root_path=repos.row(conn, row["repo_id"])["root_path"], ref=row["ref"], rules=True)


def _end(conn, row, status: str, **values) -> None:
    values |= {"status": status, "finished_at": time.time()}
    conn.execute(f"UPDATE repo_listings SET {', '.join(f'{k} = ?' for k in values)} "
                 "WHERE listing_id = ?", (*values.values(), row["listing_id"]))
    conn.execute("DELETE FROM repo_listings WHERE repo_id = ? AND ref = ? AND status != 'pending' "
                 "AND listing_id NOT IN (SELECT listing_id FROM repo_listings WHERE repo_id = ? "
                 "AND ref = ? ORDER BY listing_id DESC LIMIT ?)",
                 (row["repo_id"], row["ref"], row["repo_id"], row["ref"], KEEP))


def failed(conn, task: Task, reason: str) -> bool:
    """The worker could not read the repo. False if the task is not a listing."""
    row = _pending(conn, task.task_id)
    if row is not None:
        leases.finish(conn, task.task_id, TaskStatus.FAILED)
        add_event(conn, "task.failed", task_id=task.task_id, reason=reason[:200])
        _end(conn, row, "failed", reason=reason[:300] or "the PC could not read the repo")
    return row is not None


def _usable(path: str) -> bool:
    try:
        _PATH.validate_python(path)
    except ValidationError:
        return False
    return runtime_keys.redact(path) == path  # A name that holds a key is left out.


def finish(conn, task_id: str, node_id: str, lease_id: str, sha: str, paths: list[str],
           total: int, rules: str = "") -> Task:
    leases.require_running(conn, task_id, node_id, lease_id)
    row = _pending(conn, task_id)
    if row is None:
        raise LeaseError("this task does not list files")
    kept = sorted({p for p in paths if _usable(p)})
    _end(conn, row, "done", sha=sha, paths=json.dumps(kept), total=max(total, len(kept)),
         node_id=node_id, rules=runtime_keys.redact(project_rules.clip(rules)))
    conn.execute("UPDATE tasks SET stage = ?, verdict = ? WHERE task_id = ?",
                 (Stage.REACH, Verdict.PASS, task_id))
    leases.finish(conn, task_id, TaskStatus.DONE)
    add_event(conn, "task.done", task_id=task_id, node_id=node_id)
    return leases.get_task(conn, task_id)
