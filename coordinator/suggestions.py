"""What the assistant could help with now, for the empty chat: at most three, only from facts in the database, written by
code. Nothing starts by itself; pressing one opens something or asks a question. Reads only."""

import json
import time

from pydantic import BaseModel

from . import publish

MOST, WEEK = 3, 7 * 86400


class Suggestion(BaseModel):
    text: str
    ask: str = ""        # Sent as your message,
    chat_id: str = ""    # or this chat opens,
    tab: str = ""        # or this tab.


def _short(text: str, length: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[:length - 3] + "..."


def _undecided(conn) -> list[Suggestion]:
    rows = conn.execute("SELECT w.chat_id, w.files, w.checks, w.head_sha, r.name FROM assistant_workspaces w JOIN repos r USING (repo_id) "
                        "WHERE w.status = 'open' AND w.head_sha IS NOT NULL AND NOT EXISTS (SELECT 1 FROM assistant_messages m WHERE m.chat_id = w.chat_id "
                        "AND m.status = 'pending') ORDER BY w.updated_at DESC").fetchall()
    out = []
    for row in rows:
        failed = [k for k, v in json.loads(row["checks"]).items() if v["sha"] == row["head_sha"] and v["status"] != "passed"]
        count = len(json.loads(row["files"]))
        out.append(Suggestion(chat_id=row["chat_id"], text=f"{count} changed file{'s' * (count != 1)} in a copy of {row['name']} "
                                                           + (f"where {', '.join(failed)} fails" if failed else f"wait{'s' * (count == 1)} for Keep or Throw away")))
    return out


def _blocked(conn) -> list[Suggestion]:
    rows = conn.execute("SELECT run_id, topic FROM runs WHERE status = 'needs_review' AND removed_at IS NULL ORDER BY updated_at DESC LIMIT ?", (MOST,)).fetchall()
    return [Suggestion(text=f'Why did "{_short(r["topic"])}" stop?', ask=f"Why did the run {r['run_id'][:8]} stop, and what can I do?") for r in rows]


def _failing(conn) -> list[Suggestion]:
    """Checks that failed before any work began, by the newest report of each repo."""
    rows = conn.execute("SELECT p.name, b.checks, MAX(b.reported_at) FROM baselines b JOIN runs r USING (run_id) JOIN repos p USING (repo_id) "
                        "WHERE r.removed_at IS NULL AND b.reported_at > ? GROUP BY p.repo_id", (time.time() - WEEK,)).fetchall()
    out = []
    for row in rows:
        failed = [c["name"] for c in json.loads(row["checks"]) if c["status"] == "failed"]
        if failed:
            out.append(Suggestion(text=f"{failed[0]} failed in {row['name']} before the last run began. Find out why?",
                                  ask=f"The check {failed[0]} fails in the repo {row['name']}. Find out why and correct it."))
    return out


def _unpublished(conn) -> list[Suggestion]:
    parts = publish.ready(conn, 5)
    return [Suggestion(text=f'"{_short(p.topic)}" is finished and not on GitHub yet', tab="settings") for p in parts[:1]]


def now(conn, publisher: bool) -> list[Suggestion]:
    return [*_undecided(conn), *_blocked(conn), *_failing(conn), *(_unpublished(conn) if publisher else [])][:MOST]
