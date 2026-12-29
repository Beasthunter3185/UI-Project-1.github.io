"""Publishing finished agent branches. The coordinator only stores requests and results: the
publisher program (publisher/) holds the GitHub token and does the git work.

Nothing here runs by itself. Each row starts with a click, and only a completed run's checked
commit can be asked for. Functions take a connection inside Database.transaction().
"""

import time
import uuid

from . import bug_proof, combine, db, gates, leases, overrides, removal, repos, runtime_keys
from .errors import LeaseError, NotFound
from .loop_schema import DEFAULT_SUB_LOOP, ckpt_branch
from .publish_models import Job, PublisherJob, PublisherResult, ReadyPart, github_name

ONLINE_SECONDS = 30
# A click is for now: a request nobody picked up must not go out hours later.
EXPIRE_SECONDS = 600
_READY = """SELECT t.task_id FROM tasks t JOIN runs r USING (run_id)
    WHERE t.repo_id IS NOT NULL AND t.status = 'done' AND t.verdict IN ('PASS', 'WARN')
    AND r.status = 'completed' AND r.removed_at IS NULL
    AND IFNULL(t.bug_step, '') != 'test'  -- Its commit is in the fix, and a failing test alone is no use to anyone.
    AND (IFNULL(json_extract(t.payload, '$.sub_loop_id'), '') = 'combined' OR NOT EXISTS (
        SELECT 1 FROM tasks c WHERE c.run_id = t.run_id AND c.repo_id IS NOT NULL  -- Its parts are in it.
        AND json_extract(c.payload, '$.sub_loop_id') = 'combined'))
    AND NOT EXISTS (  -- This commit is already on this GitHub repo. A failed try stays offered.
        SELECT 1 FROM publish_jobs j JOIN repos rp ON rp.repo_id = t.repo_id
        WHERE j.task_id = t.task_id AND j.kind = 'publish' AND j.status = 'done'
        AND j.head_sha = (SELECT g.head_sha FROM gate_results g
                          WHERE g.task_id = t.task_id AND g.attempt = t.attempt LIMIT 1)
        AND RTRIM(rp.url, '/') IN ('https://github.com/' || j.github, 'https://github.com/' || j.github || '.git'))
    ORDER BY r.updated_at DESC, t.created_at LIMIT ?"""


NO_ANSWER = "The publisher stopped before it answered. Trying again is safe."


def expire(conn) -> None:
    now = time.time()
    for status, column, why in (
            ("queued", "created_at", "No publisher with this repo's folder picked it up in 10 minutes."),
            ("running", "claimed_at", NO_ANSWER)):
        conn.execute(f"UPDATE publish_jobs SET status = 'failed', message = ?, finished_at = ? "
                     f"WHERE status = ? AND {column} < ?", (why, now, status, now - EXPIRE_SECONDS))


def _part(conn, task_id: str) -> ReadyPart:
    task = leases.get_task(conn, task_id)
    run = db.run_row(conn, task.run_id) if task.run_id else None
    if run is None or task.repo_id is None:
        raise LeaseError("only a repo run's own work can be published")
    removal.require_present(conn, task.run_id)
    if run["status"] != "completed" or task.status != "done" or not gates.passed(conn, task):
        raise LeaseError("the run must be completed, with its checks passed, before publishing")
    if task.bug_step == bug_proof.TEST:
        raise LeaseError("this is only the test that shows the bug; publish the fix, which contains it")
    if not combine.is_combined(task) and repos._work_task(conn, task.run_id, combine.PART):
        raise LeaseError("this part is in the run's combined branch; publish that one")
    repo = repos.row(conn, task.repo_id)
    head = conn.execute("SELECT head_sha FROM gate_results WHERE task_id = ? AND attempt = ? LIMIT 1",
                        (task_id, task.attempt)).fetchone()["head_sha"]
    part = task.payload.get("sub_loop_id") or DEFAULT_SUB_LOOP
    return ReadyPart(
        task_id=task_id, run_id=task.run_id, topic=run["topic"], part=part,
        repo_name=repo["name"], github=github_name(repo["url"]),
        default_branch=repo["default_branch"], branch=f"agent/{task.run_id[:12]}/{part}", head_sha=head)


def ready(conn, limit: int = 20) -> list[ReadyPart]:
    found = []
    for row in conn.execute(_READY, (limit,)).fetchall():
        try:
            found.append(_part(conn, row["task_id"]))
        except LeaseError:  # Not publishable after all.
            continue
    return found


def jobs(conn, limit: int = 20) -> list[Job]:
    return [Job(**dict(r)) for r in conn.execute(
        "SELECT * FROM publish_jobs ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))]


def short_jobs(conn, count: int, more: int = 0) -> tuple[list[Job], int]:
    """The newest requests, and any older one that still needs the operator: waiting, running, or
    failed while the same work was not done later. Also how many are left out."""
    newest = conn.execute("SELECT rowid, * FROM publish_jobs ORDER BY created_at DESC, rowid DESC").fetchall()
    done, shown = set(), []
    for index, row in enumerate(newest):
        work = (row["kind"], row["repo_id"], row["task_id"])
        needed = row["status"] in ("queued", "running") or (row["status"] == "failed" and work not in done)
        if row["status"] == "done":
            done.add(work)
        if needed or index < count + more:
            shown.append(Job(**{k: row[k] for k in Job.model_fields}))
    return shown, len(newest) - len(shown)


def explain(conn, found: list[Job], folders: list[str] | None) -> list[Job]:
    """Says why a queued request waits. folders: what the running publisher offers, None if none runs."""
    wanted = dict(conn.execute("SELECT j.job_id, r.root_path FROM publish_jobs j JOIN repos r USING (repo_id) "
                               "WHERE j.status = 'queued'").fetchall())
    for job in found:
        if job.status != "queued":
            continue
        folder = wanted.get(job.job_id)
        if folder is None:
            job.message = "Its repo was removed, so nothing will come of it."
        elif folders is None:
            job.message = "Waiting: Agent Publisher is not running. Open it and press Start."
        elif folder not in folders:
            seen = ", ".join(folders[:12]) or "no repos at all"
            job.message = (f"Waiting: the publisher is running but finds no git repo called '{folder}' in its "
                           f"repo folder. It sees: {seen}.")
    return found


def cancel(conn, job_id: str) -> None:
    """Take back a request nobody has started. Nothing happened, so it leaves the list."""
    if _row(conn, job_id)["status"] != "queued":
        raise LeaseError("the publisher has already started or finished this request")
    conn.execute("DELETE FROM publish_jobs WHERE job_id = ?", (job_id,))
    db.add_event(conn, "publish.cancelled", job_id=job_id)


def clear(conn) -> None:
    """Tidy the list. Published work stays: it is why that work is not offered again. So does a
    request whose answer may still come (finish accepts a late one)."""
    conn.execute("DELETE FROM publish_jobs WHERE (status = 'failed' AND NOT (message = ? AND finished_at > ?)) "
                 "OR (status = 'done' AND kind = 'check')", (NO_ANSWER, time.time() - 3600))
    db.add_event(conn, "publish.cleared")


def _add(conn, kind: str, repo, **extra) -> Job:
    github = github_name(repo["url"])
    if github is None:
        raise LeaseError("this repo has no https://github.com/owner/name address yet")
    if conn.execute("SELECT 1 FROM publish_jobs WHERE status IN ('queued', 'running') AND kind = ? "
                    "AND repo_id = ? AND task_id IS ?", (kind, repo["repo_id"], extra.get("task_id"))).fetchone():
        raise LeaseError("this is already waiting for the publisher")
    job_id = uuid.uuid4().hex
    db._insert(conn, "publish_jobs", {
        "job_id": job_id, "kind": kind, "repo_id": repo["repo_id"], "repo_name": repo["name"],
        "github": github, "status": "queued", "created_at": time.time(), **extra})
    db.add_event(conn, "publish.requested", job_id=job_id, kind=kind, **extra)
    return Job(**dict(_row(conn, job_id)))


def _row(conn, job_id: str):
    row = conn.execute("SELECT * FROM publish_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        raise NotFound("unknown publish job")
    return row


def request_check(conn, repo_id: str) -> Job:
    expire(conn)
    return _add(conn, "check", repos.row(conn, repo_id))


def request_publish(conn, task_id: str, open_pr: bool) -> Job:
    expire(conn)
    part = _part(conn, task_id)
    repo = repos.row(conn, leases.get_task(conn, task_id).repo_id)
    if conn.execute("SELECT 1 FROM publish_jobs WHERE task_id = ? AND kind = 'publish' AND status = 'done' "
                    "AND head_sha = ? AND github = ?", (task_id, part.head_sha, part.github)).fetchone():
        raise LeaseError("this work is already on GitHub")
    return _add(conn, "publish", repo, run_id=part.run_id, task_id=task_id,
                head_sha=part.head_sha, branch=part.branch, open_pr=open_pr)


def claim(conn, folders: list[str]) -> PublisherJob | None:
    """The oldest request this publisher has the folder for."""
    expire(conn)
    for row in conn.execute("SELECT j.*, r.root_path, r.default_branch FROM publish_jobs j "
                            "JOIN repos r USING (repo_id) WHERE j.status = 'queued' "
                            "ORDER BY j.created_at").fetchall():
        if row["root_path"] not in folders:
            continue
        values = {k: row[k] for k in ("job_id", "kind", "github", "root_path", "default_branch")}
        if row["kind"] == "publish":
            try:  # The run may have been removed since the click.
                part, task = _part(conn, row["task_id"]), leases.get_task(conn, row["task_id"])
                if part.head_sha != row["head_sha"]:
                    raise LeaseError("the work changed after you clicked Publish")
            except (LeaseError, NotFound) as exc:
                _finish(conn, row["job_id"], False, str(exc), None)
                continue
            values |= {"source_branch": ckpt_branch(part.run_id, part.part, task.attempt),
                       "head_sha": row["head_sha"], "branch": row["branch"],
                       "open_pr": row["open_pr"], "title": part.topic, "body": _body(conn, part, task)}
        conn.execute("UPDATE publish_jobs SET status = 'running', claimed_at = ? WHERE job_id = ?",
                     (time.time(), row["job_id"]))
        return PublisherJob(**values)
    return None


def _body(conn, part: ReadyPart, task) -> str:
    checks = conn.execute("SELECT check_name, status, output, known FROM gate_results WHERE task_id = ? AND attempt = ? "
                          "ORDER BY gate_id", (task.task_id, task.attempt)).fetchall()
    lines = [f"Part `{part.part}` of agent run `{part.run_id}`, written by AI agents.", "",
             "Checks on the agent's PC: " + ", ".join(f"{c['check_name']} {gates.words(c)}" for c in checks) + "."]
    for o in overrides.of_work(conn, task.task_id):
        # As code, so that nothing in it can mention someone, link or hide text on GitHub.
        lines += ["", f"The {o.role or 'reviewer'} blocked this work. The operator accepted it anyway: "
                      f"`{o.reason.replace('`', chr(39))}`"]
    lines += ["", "Please read the changes before you merge."]
    return "\n".join(lines)


def _finish(conn, job_id: str, ok: bool, message: str, pr_url: str | None) -> None:
    conn.execute("UPDATE publish_jobs SET status = ?, message = ?, pr_url = ?, finished_at = ? "
                 "WHERE job_id = ?", ("done" if ok else "failed", runtime_keys.snippet(message, 400),
                                      pr_url, time.time(), job_id))
    db.add_event(conn, "publish.finished", job_id=job_id, ok=ok)


def finish(conn, job_id: str, result: PublisherResult) -> None:
    row = _row(conn, job_id)
    # A late answer still counts: what happened on GitHub is a fact, even after the timeout.
    if row["claimed_at"] is None or row["status"] == "done":
        raise LeaseError("this job is not waiting for a result")
    if result.pr_url and not result.pr_url.lower().startswith(f"https://github.com/{row['github']}/pull/".lower()):
        raise LeaseError("the pull request belongs to another repo")
    _finish(conn, job_id, result.ok, result.message, result.pr_url)
