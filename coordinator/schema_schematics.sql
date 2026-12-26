-- Schematic sessions and saved settings (schema version 14). Applied after schema_repos.sql,
-- with the same rule: every statement must be idempotent. New tables only.

CREATE TABLE IF NOT EXISTS schematic_sessions (
    session_id     TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    repo_id        TEXT REFERENCES repos(repo_id),
    allow_cloud    INTEGER NOT NULL DEFAULT 0,  -- 1: may be sent to a cloud model even though
                                                --    the repo does not allow cloud reviewers
    status         TEXT NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'frozen', 'handed_off', 'archived')),
    frozen_version INTEGER,
    run_id         TEXT REFERENCES runs(run_id),
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    archived_from  TEXT                          -- the status restore goes back to; NULL: not known
);

-- Turns. Only a pending one (a reply that is still being generated) may change.
CREATE TABLE IF NOT EXISTS schematic_messages (
    message_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES schematic_sessions(session_id),
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    mode          TEXT NOT NULL DEFAULT 'chat' CHECK (mode IN ('chat', 'draft', 'critique')),
    content       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'done' CHECK (status IN ('pending', 'done', 'failed')),
    reason        TEXT NOT NULL DEFAULT '',
    provider_id   TEXT,
    model         TEXT,
    input_tokens  INTEGER,                      -- null: the provider did not report it
    output_tokens INTEGER,
    base_version  INTEGER NOT NULL DEFAULT 0,   -- the draft this reply is about
    created_at    REAL NOT NULL,
    started_at    REAL,
    finished_at   REAL,
    task_id       TEXT REFERENCES tasks(task_id),  -- while the PC is writing it (schematic_local.py)
    node_id       TEXT,                         -- the PC that wrote it; NULL: a cloud provider
    fallbacks     TEXT NOT NULL DEFAULT '[]',   -- JSON: list entries passed over, and why
    dropped_chars INTEGER,                      -- old chat the model was not shown; NULL: unknown
    model_options TEXT,                         -- JSON: the codes this reply could suggest
    suggestions   TEXT                          -- JSON: part -> role -> model it suggested
);
CREATE INDEX IF NOT EXISTS idx_schematic_messages ON schematic_messages(session_id, message_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_schematic_one_pending
    ON schematic_messages(session_id) WHERE status = 'pending';

CREATE TRIGGER IF NOT EXISTS schematic_messages_final BEFORE UPDATE ON schematic_messages
WHEN OLD.status != 'pending'
BEGIN
    SELECT RAISE(ABORT, 'schematic messages are append-only');
END;

CREATE TRIGGER IF NOT EXISTS schematic_messages_no_delete BEFORE DELETE ON schematic_messages
BEGIN
    SELECT RAISE(ABORT, 'schematic messages are append-only');
END;

-- Each version is one whole validated JSON document, so a draft is never half saved.
CREATE TABLE IF NOT EXISTS schematic_drafts (
    session_id TEXT NOT NULL REFERENCES schematic_sessions(session_id),
    version    INTEGER NOT NULL,
    document   TEXT NOT NULL,
    author     TEXT NOT NULL CHECK (author IN ('operator', 'planner')),
    created_at REAL NOT NULL,
    message_id INTEGER REFERENCES schematic_messages(message_id),  -- the reply that wrote it
    PRIMARY KEY (session_id, version)
);

CREATE TRIGGER IF NOT EXISTS schematic_drafts_no_update BEFORE UPDATE ON schematic_drafts
BEGIN
    SELECT RAISE(ABORT, 'schematic drafts are append-only');
END;

CREATE TRIGGER IF NOT EXISTS schematic_drafts_no_delete BEFORE DELETE ON schematic_drafts
BEGIN
    SELECT RAISE(ABORT, 'schematic drafts are append-only');
END;

-- Non-secret settings only (app_config.py). Never a key, URL or token.
CREATE TABLE IF NOT EXISTS app_config (
    name       TEXT PRIMARY KEY,
    value      TEXT NOT NULL,                   -- JSON
    updated_at REAL NOT NULL
);
