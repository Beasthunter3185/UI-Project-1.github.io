-- Repositories and verification results (schema version 13). Applied right after schema.sql,
-- with the same rule: every statement must be idempotent.

-- Repositories the operator lets agents work on. The coordinator never opens root_path: it is
-- one folder name that each worker looks up under its own WORKER_REPOS_ROOT.
CREATE TABLE IF NOT EXISTS repos (
    repo_id            TEXT PRIMARY KEY,
    name               TEXT NOT NULL UNIQUE,
    root_path          TEXT NOT NULL UNIQUE COLLATE NOCASE,
    url                TEXT,                        -- where the publisher may push agent/ branches
    default_branch     TEXT NOT NULL,
    allow_cloud_review INTEGER NOT NULL DEFAULT 0,  -- 1: diffs may be sent to a cloud reviewer
    created_at         REAL NOT NULL,
    tools              TEXT NOT NULL DEFAULT '[]'   -- JSON list of tool ids that are switched on
);

-- One row per check of a task attempt. output is shortened and redacted before it gets here.
CREATE TABLE IF NOT EXISTS gate_results (
    gate_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id           TEXT NOT NULL REFERENCES runs(run_id),
    task_id          TEXT NOT NULL REFERENCES tasks(task_id),
    attempt          INTEGER NOT NULL,
    node_id          TEXT NOT NULL,
    check_name       TEXT NOT NULL,
    required         INTEGER NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'timeout', 'error')),
    exit_code        INTEGER,
    duration_seconds REAL NOT NULL,
    output           TEXT NOT NULL DEFAULT '',
    head_sha         TEXT NOT NULL,                 -- the commit that was checked
    created_at       REAL NOT NULL,
    UNIQUE (task_id, attempt, check_name)
);
CREATE INDEX IF NOT EXISTS idx_gate_results_run ON gate_results(run_id, gate_id);

CREATE TRIGGER IF NOT EXISTS gate_results_no_update BEFORE UPDATE ON gate_results
BEGIN
    SELECT RAISE(ABORT, 'gate results are append-only');
END;

CREATE TRIGGER IF NOT EXISTS gate_results_no_delete BEFORE DELETE ON gate_results
BEGIN
    SELECT RAISE(ABORT, 'gate results are append-only');
END;
