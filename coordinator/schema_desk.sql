-- What the assistant asked a PC to do for one message (desk.py, version 28). Idempotent, new tables only.
-- Results go into the message, not here.
CREATE TABLE IF NOT EXISTS desk_jobs (
    job_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER REFERENCES assistant_messages(message_id) ON DELETE CASCADE,  -- NULL: the operator pressed Keep or Throw away
    workspace_id TEXT,                         -- the copy it changes (assistant_workspaces)
    command     TEXT NOT NULL,
    fields      TEXT NOT NULL,                 -- JSON: the command as the model gave it, checked
    request     TEXT NOT NULL,                 -- JSON: requests.DeskJob, as the PC gets it
    about       TEXT NOT NULL,                 -- a repo id, or folder:<pc>:<name>
    node_id     TEXT REFERENCES nodes(node_id), -- NULL: any PC that has the repo
    level       INTEGER NOT NULL DEFAULT 1,    -- the worker must report at least this much (hardware.desk)
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    task_id     TEXT NOT NULL REFERENCES tasks(task_id),
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_desk_jobs_task ON desk_jobs(task_id);
CREATE INDEX IF NOT EXISTS idx_desk_jobs_message ON desk_jobs(message_id);

-- A copy of a repo in which one chat may change files (workspaces.py): a branch of its own on one PC.
CREATE TABLE IF NOT EXISTS assistant_workspaces (
    workspace_id TEXT PRIMARY KEY,
    chat_id      TEXT NOT NULL,
    repo_id      TEXT NOT NULL,
    node_id      TEXT NOT NULL REFERENCES nodes(node_id),
    branch       TEXT NOT NULL,
    base_sha     TEXT,                          -- NULL until the first change
    head_sha     TEXT,
    files        TEXT NOT NULL DEFAULT '[]',    -- JSON: what differs from the base
    diff         TEXT NOT NULL DEFAULT '',      -- for the operator's eyes; emptied at the end
    checks       TEXT NOT NULL DEFAULT '{}',    -- JSON: name -> {status, sha}
    shot         TEXT NOT NULL DEFAULT '',      -- the newest picture of its app, base64; emptied at the end
    shot_sha     TEXT,                          -- of which state
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'keeping', 'kept', 'dropping', 'dropped')),
    reason       TEXT NOT NULL DEFAULT '',      -- why keeping or throwing away did not work
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_workspace_one_open
    ON assistant_workspaces(chat_id, repo_id) WHERE status NOT IN ('kept', 'dropped');

-- What the assistant asked the operator for (permits.py). A chat's end does not remove it.
CREATE TABLE IF NOT EXISTS assistant_permits (
    permit_id    TEXT PRIMARY KEY,
    chat_id      TEXT NOT NULL,
    message_id   INTEGER NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES assistant_workspaces(workspace_id),
    kind         TEXT NOT NULL,
    command      TEXT NOT NULL,
    fields       TEXT NOT NULL,                 -- JSON: short, for the list
    request      TEXT NOT NULL,                 -- JSON: requests.DeskJob, exactly what is done after a yes
    created_at   REAL NOT NULL,
    answer       TEXT CHECK (answer IN ('once', 'chat', 'no', 'expired')),
    answered_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_permits_open ON assistant_permits(created_at) WHERE answer IS NULL;
CREATE TRIGGER IF NOT EXISTS permits_answered_once BEFORE UPDATE ON assistant_permits
WHEN OLD.answer IS NOT NULL OR NEW.request IS NOT OLD.request OR NEW.kind IS NOT OLD.kind OR NEW.workspace_id IS NOT OLD.workspace_id
BEGIN SELECT RAISE(ABORT, 'a permission is never changed'); END;
CREATE TRIGGER IF NOT EXISTS permits_kept BEFORE DELETE ON assistant_permits
BEGIN SELECT RAISE(ABORT, 'assistant_permits is append-only'); END;

-- Everything asked, allowed, changed, kept or thrown away. Append-only; never the contents of a file.
CREATE TABLE IF NOT EXISTS assistant_log (
    entry_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at           REAL NOT NULL,
    chat_id      TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    what         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assistant_log ON assistant_log(workspace_id, entry_id);
CREATE TRIGGER IF NOT EXISTS assistant_log_no_update BEFORE UPDATE ON assistant_log
BEGIN SELECT RAISE(ABORT, 'assistant_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS assistant_log_no_delete BEFORE DELETE ON assistant_log
BEGIN SELECT RAISE(ABORT, 'assistant_log is append-only'); END;
