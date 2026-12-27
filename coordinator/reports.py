"""Keeps each run's summary.md and status.json in step with the database."""

import asyncio
import json
import logging
from datetime import datetime, timezone

from . import artifacts, closing_report, db, overrides, run_story

log = logging.getLogger(__name__)


def _cell(value) -> str:
    """One inert Markdown table cell; reasons and topics are untrusted text."""
    text = " ".join(str("-" if value in (None, "") else value).split())
    for char, safe in (("\\", "\\\\"), ("|", "\\|"), ("<", "&lt;"), ("[", "\\["),
                       ("`", "\\`")):
        text = text.replace(char, safe)
    return text[:300]


def _table(header: list[str], rows: list[list]) -> list[str]:
    if not rows:
        return ["None yet."]
    return [f"| {' | '.join(header)} |", "|" + "---|" * len(header),
            *(f"| {' | '.join(map(_cell, row))} |" for row in rows)]


def _time(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


_GIT_FIELDS = ("repo", "base_branch", "branch", "commit_sha")


def _unblocks(conn, run_id: str) -> list[dict]:
    return [{"at": row["ts"], "note": json.loads(row["data"])["note"]} for row in conn.execute(
        "SELECT ts, data FROM events WHERE type = 'run.unblocked' "
        "AND json_extract(data, '$.run_id') = ? ORDER BY id", (run_id,))]


def _story(conn, run_id: str) -> list[str]:
    story = run_story.tell(conn, run_id)
    marks = {"ok": "done", "info": "", "warn": "warning", "fail": "problem"}
    head = [_cell(story.headline)] + ([f"Next: {_cell(story.next_step)}"] if story.next_step else [])
    return [*head, "", *_table(["Time", "Who", "What", ""],
                               [[_time(s.at), s.who, s.what, marks[s.tone]] for s in story.steps])]


def _closing(conn, root, run_id: str) -> list[str]:
    report = closing_report.write(conn, root, run_id) if root else None
    lines = ["", "## Closing report"] if report else []
    for section in report.sections if report else []:
        lines += ["", f"### {section.title}", "", *(f"- {_cell(line)}" for line in section.lines)]
    return lines


def render_summary(conn, run, root=None) -> str:
    run_id = run["run_id"]
    tasks = db.task_rows_for_run(conn, run_id)
    history = [json.loads(row["data"]) for row in conn.execute(
        "SELECT data FROM events WHERE type = 'task.verdict' "
        "AND json_extract(data, '$.run_id') = ? ORDER BY id", (run_id,))]
    taken = overrides.accepted(conn, run_id)
    fields = [(name, run[name]) for name in ("run_id", "status", "stage", "max_retries")]
    fields += [(name, run[name]) for name in _GIT_FIELDS if run[name]]
    fields += [("created", _time(run["created_at"])), ("updated", _time(run["updated_at"]))]
    lines = [f"# {_cell(run['topic'])}", "",
             *_table(["Field", "Value"], [list(f) for f in fields]),
             *_closing(conn, root, run_id), "", "## Run story", "", *_story(conn, run_id),
             "", "## Tasks", "",
             *_table(["Task", "Role", "Topic", "Status", "Verdict", "Attempts", "Failures", "Backend",
                      "Model"],
                     [[t["task_id"][:12], t["role"], t["topic"], t["status"], t["verdict"],
                       t["attempt"], t["failures"], t["backend"], t["model"]] for t in tasks]),
             "", "## Verdict history", "",
             *_table(["Task", "Role", "Attempt", "Verdict", "Reason"],
                     [[h["task_id"][:12], h["role"], h["attempt"], h["verdict"], h["reason"]]
                      for h in history]),
             "", "## Operator notes", "",
             *_table(["Unblocked", "Note"], [[_time(u["at"]), u["note"]]
                                             for u in _unblocks(conn, run_id)]),
             *(["", "## Accepted reviews", "", *_table(
                 ["Time", "Reviewer", "Attempt", "Your reason"],
                 [[_time(o.created_at), o.role, o.attempt, o.reason] for o in taken])] if taken else []),
             "", "## Artifacts", "",
             *_table(["Role", "Kind", "File", "Bytes", "SHA-256", "Path"],
                     [[a["role"], a["kind"], a["filename"], a["size_bytes"], a["sha256"],
                       a["rel_path"]] for a in db.artifact_rows_for_run(conn, run_id)])]
    return "\n".join(lines) + "\n"


def flush(database: db.Database, root) -> None:
    """Rewrite the files of every run changed since its last report.

    Each run is written under the database write lock, so an older snapshot can
    never overwrite a newer one. A failed write stays pending for the next call.
    """
    with database.transaction() as conn:
        pending = [row["run_id"] for row in conn.execute(
            "SELECT run_id FROM runs WHERE reported_at IS NULL OR reported_at != updated_at")]
    for run_id in pending:
        try:
            with database.transaction() as conn:
                run = db.run_row(conn, run_id)
                directory = artifacts.resolve_inside(root, run["run_dir"])
                directory.mkdir(parents=True, exist_ok=True)
                status = {key: run[key] for key in
                          ("run_id", "stage", "status", "created_at", "updated_at")}
                status |= {key: run[key] for key in _GIT_FIELDS if run[key]}
                unblocks = _unblocks(conn, run_id)
                if unblocks:
                    status["last_unblock"] = unblocks[-1]
                artifacts.write_atomic(directory / "status.json",
                                       json.dumps(status, indent=2).encode())
                artifacts.write_atomic(directory / "summary.md",
                                       render_summary(conn, run, root).encode())
                conn.execute("UPDATE runs SET reported_at = updated_at WHERE run_id = ?",
                             (run_id,))
        except (OSError, ValueError):
            log.exception("could not write the report for run %s", run_id)


class ReportMiddleware:
    """After a state-changing request has committed, flush before replying."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)

        async def flush_then_send(message):
            if message["type"] == "http.response.start":
                state = scope["app"].state
                try:
                    await asyncio.to_thread(flush, state.db, state.runs_root)
                except Exception:  # A report must never turn a committed change into a 500.
                    log.exception("report flush failed")
            await send(message)

        await self.app(scope, receive, flush_then_send)
