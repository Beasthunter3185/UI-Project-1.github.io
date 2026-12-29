"""Create or upgrade the database in one transaction.

Version 0: the original tables. Version 2 added runs and artifacts (both report
user_version 0 or 2). Version 8 added checkpoints, action_items and providers.free_only.
Version 29 adds assistant_messages.planning.
Version 28 adds the assistant's jobs for a PC and its workspaces (schema_desk.sql, new tables only) and assistant_messages.spoken, steps and todo.
Version 30 adds tasks.bug_step and gate_results.known (bug_proof.py).
Version 27 adds the assistant tables (schema_assistant.sql), repo_looks, repo_listings.rules and runs.fix_of.
Version 26 adds provider_hours, the daily limits of providers and tasks.tried.
Version 25 adds model_checks (schema_checks.sql, new table only).
Version 24 adds schematic_sessions.archived_from (plain ADD COLUMN).
Version 23 adds review_overrides (new table) and the review_blocked trigger (rebuild, as for 9).
Version 22 adds baselines (schema_repos.sql, new table only).
Version 21 adds repos.tools and runs.tools (tools.py; plain ADD COLUMNs).
Version 20 adds enrollments and node_tokens (schema_enroll.sql) and nodes.load.
Version 19 adds publish_jobs (schema_publish.sql, new table only).
Version 18 adds schematic_sources and repo_listings (schema_sources.sql), two nullable columns
on schematic_messages, nodes.resume_until and three columns on tasks (reassign.py). Version 17 adds schematic_drafts.message_id and schematic_messages.dropped_chars (plain ADD
COLUMNs). Version 16 adds tasks.allowed_files, token_usage.prompt_seconds and three columns on
schematic_messages (plain ADD COLUMNs). Version 15 adds runs.removed_at (likewise).
Version 14 adds the schematic tables and app_config (schema_schematics.sql, new tables only).
Version 13 adds repos and gate_results (schema_repos.sql) and nullable columns on runs and
tasks. Version 12 adds the token_usage table (new table only). Version 11 adds the notifications table (new table only). Version 10 adds providers.rpm (a plain ADD COLUMN). Version 9: action_items.trigger also accepts repo_setup_suggested (a CHECK cannot be
altered, so that table is rebuilt). Each step checks the actual columns,
so it is safe to repeat.
"""

import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
REPOS_PATH = Path(__file__).with_name("schema_repos.sql")
SCHEMATICS_PATH = Path(__file__).with_name("schema_schematics.sql")
SOURCES_PATH = Path(__file__).with_name("schema_sources.sql")
PUBLISH_PATH = Path(__file__).with_name("schema_publish.sql")
ENROLL_PATH = Path(__file__).with_name("schema_enroll.sql")
CHECKS_PATH = Path(__file__).with_name("schema_checks.sql")
ASSISTANT_PATH = Path(__file__).with_name("schema_assistant.sql")
DESK_PATH = Path(__file__).with_name("schema_desk.sql")
SCHEMA_VERSION = 30

RENAMED_COLUMNS = {"runs": {"slug": "topic_slug", "path": "run_dir"}}
ADDED_COLUMNS = {
    "nodes": {"registered_at": "REAL", "last_heartbeat_at": "REAL",
              "active_model": "TEXT", "backend": "TEXT", "vram_mb": "INTEGER",
              "resume_until": "REAL", "load": "TEXT"},
    "node_roles": {"declared": "INTEGER NOT NULL DEFAULT 1",
                   "approved": "INTEGER NOT NULL DEFAULT 0", "approved_at": "REAL"},
    "runs": {"repo": "TEXT", "branch": "TEXT",
             "stage": "TEXT NOT NULL DEFAULT 'FAN_OUT' CHECK (stage IN ('FAN_OUT', "
                      "'ISOLATE', 'RUN', 'GOVERN', 'TRACE', 'REACH', 'BLOCKED'))",
             "max_retries": "INTEGER NOT NULL DEFAULT 2",
             "updated_at": "REAL NOT NULL DEFAULT 0", "reported_at": "REAL",
             "base_branch": "TEXT", "commit_sha": "TEXT", "provider_id": "TEXT",
             "kind": "TEXT", "model": "TEXT", "backend": "TEXT NOT NULL DEFAULT 'ollama'",
             "repo_id": "TEXT REFERENCES repos(repo_id)", "base_ref": "TEXT",
             "max_rounds": "INTEGER", "stop_hook_policy": "TEXT", "repo_node_id": "TEXT", "removed_at": "REAL",
             "fix_of": "TEXT", "tools": "TEXT NOT NULL DEFAULT '[]'"},
    "repos": {"tools": "TEXT NOT NULL DEFAULT '[]'"},
    "tasks": {"run_id": "TEXT REFERENCES runs(run_id)", "role": "TEXT",
              "parent_task_id": "TEXT REFERENCES tasks(task_id)",
              "attempt": "INTEGER NOT NULL DEFAULT 0", "verdict": "TEXT",
              "claimed_by": "TEXT REFERENCES nodes(node_id)", "claimed_at": "REAL",
              "lease_id": "TEXT", "failures": "INTEGER NOT NULL DEFAULT 0", "provider_id": "TEXT", "kind": "TEXT",
              "model": "TEXT", "backend": "TEXT NOT NULL DEFAULT 'ollama'",
              "outages": "INTEGER NOT NULL DEFAULT 0", "not_before": "REAL",
              "repo_id": "TEXT REFERENCES repos(repo_id)", "worktree_path": "TEXT",
              "work_branch": "TEXT", "base_sha": "TEXT", "allowed_files": "TEXT",
              "dropped_by": "TEXT", "drops": "INTEGER NOT NULL DEFAULT 0", "no_worker_since": "REAL",
              "tried": "TEXT", "bug_step": "TEXT"},
    "gate_results": {"known": "INTEGER NOT NULL DEFAULT 0"},
    "token_usage": {"prompt_seconds": "REAL"},
    "assistant_messages": {"spoken": "INTEGER NOT NULL DEFAULT 0", "steps": "INTEGER NOT NULL DEFAULT 0", "todo": "TEXT NOT NULL DEFAULT '[]'",
                           "planning": "TEXT NOT NULL DEFAULT '{}'"},
    "schematic_messages": {"task_id": "TEXT REFERENCES tasks(task_id)", "node_id": "TEXT",
                           "fallbacks": "TEXT NOT NULL DEFAULT '[]'", "dropped_chars": "INTEGER",
                           "model_options": "TEXT", "suggestions": "TEXT"},
    "schematic_sessions": {"archived_from": "TEXT"},
    "repo_listings": {"rules": "TEXT NOT NULL DEFAULT ''"},
    "schematic_drafts": {"message_id": "INTEGER REFERENCES schematic_messages(message_id)"},
    "providers": {"free_only": "INTEGER NOT NULL DEFAULT 0", "rpm": "INTEGER",
                  "daily_requests": "INTEGER", "daily_tokens": "INTEGER"},
}

# Run once, when the named column is first added.
BACKFILLS = {
    ("nodes", "registered_at"): "UPDATE nodes SET registered_at = last_seen",
    ("nodes", "vram_mb"):
        "UPDATE nodes SET vram_mb = (SELECT MAX(json_extract(value, '$.vram_mb')) "
        "FROM json_each(nodes.hardware, '$.gpus'))",
    ("runs", "updated_at"): "UPDATE runs SET updated_at = created_at",
    ("tasks", "lease_id"):
        "UPDATE tasks SET attempt = 1, (lease_id, claimed_by) = "
        "(SELECT lease_id, node_id FROM leases WHERE leases.task_id = tasks.task_id) "
        "WHERE task_id IN (SELECT task_id FROM leases)",
}

# Version 2 keyed artifacts on (run, role, filename). Rows that share a filename
# across roles would collide on the new key, so later ones get a distinct kind.
_COPY_ARTIFACTS = """
INSERT INTO artifacts (artifact_id, run_id, task_id, node_id, role, kind, filename,
                       rel_path, content_type, size_bytes, sha256, created_at)
SELECT artifact_id, run_id, task_id, node_id, role,
       CASE ROW_NUMBER() OVER (
                PARTITION BY run_id, IFNULL(task_id, ''), filename COLLATE NOCASE
                ORDER BY created_at, artifact_id)
            WHEN 1 THEN 'output' ELSE 'dup-' || rowid END,
       filename, path, 'application/octet-stream', size_bytes, sha256, created_at
FROM artifacts_v2
"""


_COPY_ACTIONS = """
INSERT INTO action_items (action_id, run_id, trigger, ref, detail, status, created_at, resolved_at)
SELECT action_id, run_id, trigger, ref, detail, status, created_at, resolved_at
FROM action_items_v8
"""


def _actions_need_rebuild(conn: sqlite3.Connection) -> bool:
    """True while action_items still has an older CHECK list. Reads the real DDL, not user_version."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'action_items'").fetchone()
    return row is not None and "review_blocked" not in row[0]


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _statements(sql: str):
    # executescript() would commit part-way, so statements are run one at a time.
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            yield buffer
            buffer = ""


def _upgrade(conn: sqlite3.Connection) -> None:
    for table, renames in RENAMED_COLUMNS.items():
        for old, new in renames.items():
            if old in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
    added = set()
    for table, columns in ADDED_COLUMNS.items():
        present = _columns(conn, table)
        for name, ddl in columns.items():
            if present and name not in present:  # An absent table is created whole.
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                added.add((table, name))
    # A table constraint cannot be altered away, so artifacts is rebuilt.
    present = _columns(conn, "artifacts")
    rebuild = bool(present) and "kind" not in present
    if rebuild:
        conn.execute("ALTER TABLE artifacts RENAME TO artifacts_v2")
    conn.execute("DROP INDEX IF EXISTS idx_tasks_queue")  # Now idx_tasks_claim.
    rebuild_actions = _actions_need_rebuild(conn)
    if rebuild_actions:
        conn.execute("ALTER TABLE action_items RENAME TO action_items_v8")
        # Indexes follow a renamed table under their old names; schema.sql must recreate them.
        conn.execute("DROP INDEX IF EXISTS idx_actions_open")
        conn.execute("DROP INDEX IF EXISTS idx_actions_status")
    for path in (SCHEMA_PATH, REPOS_PATH, SCHEMATICS_PATH, SOURCES_PATH, PUBLISH_PATH, ENROLL_PATH,
                 CHECKS_PATH, ASSISTANT_PATH, DESK_PATH):
        for statement in _statements(path.read_text(encoding="utf-8")):
            conn.execute(statement)
    if rebuild:
        conn.execute(_COPY_ARTIFACTS)
        conn.execute("DROP TABLE artifacts_v2")  # Nothing references artifacts.
    if rebuild_actions:
        conn.execute(_COPY_ACTIONS)
        conn.execute("DROP TABLE action_items_v8")  # Nothing references action_items.
    for key, statement in BACKFILLS.items():
        if key in added:
            conn.execute(statement)


def init_db(conn: sqlite3.Connection) -> None:
    """Bring the database to SCHEMA_VERSION, or leave it untouched on failure."""
    conn.execute("PRAGMA journal_mode=WAL")  # Persisted; not allowed in a transaction.
    # IMMEDIATE so two processes starting together cannot both upgrade.
    conn.execute("BEGIN IMMEDIATE")
    try:
        _upgrade(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
