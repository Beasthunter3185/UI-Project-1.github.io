-- Requests to put finished agent branches on GitHub (schema version 19). Idempotent.
-- Only the operator creates a row; only the publisher program (publisher/) carries it out.
CREATE TABLE IF NOT EXISTS publish_jobs (
    job_id      TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('check', 'publish')),
    repo_id     TEXT NOT NULL,              -- no foreign key: the history outlives the repo
    repo_name   TEXT NOT NULL,
    github      TEXT NOT NULL,              -- owner/name when the request was made
    run_id      TEXT,
    task_id     TEXT,
    head_sha    TEXT,                       -- the commit whose checks passed
    branch      TEXT,                       -- agent/<run>/<part>, the branch on GitHub
    open_pr     INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    message     TEXT,
    pr_url      TEXT,
    created_at  REAL NOT NULL,
    claimed_at  REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_publish_jobs ON publish_jobs(status, created_at);
