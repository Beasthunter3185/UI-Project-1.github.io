-- Repos a schematic is about, and file names read from them (schema version 18). Applied after
-- schema_schematics.sql, with the same rule: every statement must be idempotent.

-- A source is never removed: the chat may already be about it, and dropping a private repo would
-- let a cloud model read that chat. A source that no part uses simply makes no run.
CREATE TABLE IF NOT EXISTS schematic_sources (
    session_id  TEXT NOT NULL REFERENCES schematic_sessions(session_id),
    repo_id     TEXT NOT NULL REFERENCES repos(repo_id),
    base_ref    TEXT,                          -- branch or commit; NULL: the repo's default branch
    allow_cloud INTEGER NOT NULL DEFAULT 0,    -- 1: consent to send this chat to a cloud model
    run_id      TEXT REFERENCES runs(run_id),  -- the run its parts became
    created_at  REAL NOT NULL,
    PRIMARY KEY (session_id, repo_id)
);

-- Sessions from before version 18 had one repo, kept in schematic_sessions.
INSERT INTO schematic_sources (session_id, repo_id, allow_cloud, run_id, created_at)
SELECT session_id, repo_id, allow_cloud, CASE status WHEN 'handed_off' THEN run_id END, created_at
FROM schematic_sessions s WHERE repo_id IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM schematic_sources x WHERE x.session_id = s.session_id);

-- File names at one commit, never contents. Filled in by a worker (repo_listing.py).
CREATE TABLE IF NOT EXISTS repo_listings (
    listing_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id     TEXT NOT NULL REFERENCES repos(repo_id),
    ref         TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    reason      TEXT NOT NULL DEFAULT '',
    sha         TEXT,
    paths       TEXT NOT NULL DEFAULT '[]',    -- JSON
    total       INTEGER NOT NULL DEFAULT 0,    -- files in the commit; more than stored: cut off
    rules       TEXT NOT NULL DEFAULT '',       -- the repo's AGENTS.md at that commit (project_rules.py)
    node_id     TEXT,
    task_id     TEXT NOT NULL REFERENCES tasks(task_id),
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_repo_listings ON repo_listings(repo_id, ref, listing_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_repo_listings_pending
    ON repo_listings(repo_id, ref) WHERE status = 'pending';

-- What a planning model asked to see in a repo (repo_looks.py, version 27). `results` holds file
-- contents only until the message is answered.
CREATE TABLE IF NOT EXISTS repo_looks (
    look_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL REFERENCES schematic_messages(message_id),
    repo_id     TEXT NOT NULL REFERENCES repos(repo_id),
    ref         TEXT NOT NULL,
    requests    TEXT NOT NULL,                 -- JSON: [["READ", "path"], ...]
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    results     TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    task_id     TEXT NOT NULL REFERENCES tasks(task_id),
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_repo_looks ON repo_looks(message_id, look_id);
CREATE INDEX IF NOT EXISTS idx_repo_looks_task ON repo_looks(task_id);
