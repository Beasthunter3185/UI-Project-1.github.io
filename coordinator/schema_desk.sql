-- What the assistant asked a PC to do for one message (desk.py, version 28). Idempotent, new tables only.
-- Results go into the message, not here.
CREATE TABLE IF NOT EXISTS desk_jobs (
    job_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL REFERENCES assistant_messages(message_id) ON DELETE CASCADE,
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
