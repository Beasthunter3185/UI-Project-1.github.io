-- The assistant chat (schema version 27). Idempotent, new tables only.
-- A chat is kept until the operator removes it; removing it deletes its rows.
CREATE TABLE IF NOT EXISTS assistant_chats (
    chat_id    TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS assistant_messages (
    message_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       TEXT NOT NULL REFERENCES assistant_chats(chat_id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    status        TEXT NOT NULL DEFAULT 'done' CHECK (status IN ('pending', 'done', 'failed')),
    content       TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL DEFAULT '',
    lookups       TEXT NOT NULL DEFAULT '[]',   -- JSON: commands that only looked, with what they found
    card          TEXT,                         -- JSON: the command it proposes. Nothing ran yet.
    pressed_at    REAL,                         -- when the operator used that card
    spoken        INTEGER NOT NULL DEFAULT 0,   -- asked in live mode: the answer is heard, not read
    steps         INTEGER NOT NULL DEFAULT 0,   -- how often a model was asked and went on (assistant_work.py)
    todo          TEXT NOT NULL DEFAULT '[]',   -- JSON: its to-do list, {text, done}
    planning      TEXT NOT NULL DEFAULT '{}',   -- JSON: the model that thinks ahead (assistant_lead.py): due, asked, tried, notes
    repos         TEXT NOT NULL DEFAULT '[]',   -- JSON: repos this answer may say something about
    malformed     INTEGER NOT NULL DEFAULT 0,   -- commands that could not be used
    provider_id   TEXT,
    model         TEXT,
    node_id       TEXT,                         -- the PC that wrote it; NULL: a cloud provider
    input_tokens  INTEGER,
    output_tokens INTEGER,
    fallbacks     TEXT NOT NULL DEFAULT '[]',   -- JSON: models passed over, and why
    task_id       TEXT REFERENCES tasks(task_id),  -- while a PC is writing
    created_at    REAL NOT NULL,
    started_at    REAL,
    finished_at   REAL
);
CREATE INDEX IF NOT EXISTS idx_assistant_messages ON assistant_messages(chat_id, message_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assistant_one_pending
    ON assistant_messages(chat_id) WHERE status = 'pending';
