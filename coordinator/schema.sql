-- Coordinator schema (version: migrate.SCHEMA_VERSION; repos are in schema_repos.sql). Applied by migrate.init_db() on every start, so
-- every statement must be idempotent. A new column on an existing table also
-- needs an entry in migrate.ADDED_COLUMNS.

CREATE TABLE IF NOT EXISTS nodes (
    node_id           TEXT PRIMARY KEY,
    hardware          TEXT NOT NULL,
    compute_enabled   INTEGER NOT NULL DEFAULT 0,
    last_seen         REAL NOT NULL,      -- latest register or heartbeat; drives "online"
    registered_at     REAL,               -- first registration
    last_heartbeat_at REAL,               -- NULL until the first heartbeat
    active_model      TEXT,
    backend           TEXT,               -- e.g. ollama, huggingface
    vram_mb           INTEGER,
    resume_until      REAL,               -- until then a restart turns compute on again (overnight.py)
    load              TEXT                -- latest load as JSON (node_load.py)
);

-- declared: the worker says it can. approved: the operator allows it.
-- Only approved roles can claim role-restricted tasks.
CREATE TABLE IF NOT EXISTS node_roles (
    node_id     TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    role        TEXT NOT NULL,
    declared    INTEGER NOT NULL DEFAULT 1,
    approved    INTEGER NOT NULL DEFAULT 0,
    approved_at REAL,
    PRIMARY KEY (node_id, role)
);

CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    topic       TEXT NOT NULL,
    topic_slug  TEXT NOT NULL,
    repo        TEXT,
    branch      TEXT,                     -- work branch
    base_branch TEXT,
    commit_sha  TEXT,
    stage       TEXT NOT NULL DEFAULT 'FAN_OUT' CHECK (stage IN
                ('FAN_OUT', 'ISOLATE', 'RUN', 'GOVERN', 'TRACE', 'REACH', 'BLOCKED')),
    status      TEXT NOT NULL,
    max_retries INTEGER NOT NULL DEFAULT 2,
    spec        TEXT NOT NULL,
    run_dir     TEXT NOT NULL UNIQUE,     -- relative to the runs root, '/' separated
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL DEFAULT 0,
    reported_at REAL,                     -- updated_at covered by summary.md
    provider_id TEXT,                     -- default for the run's tasks
    kind        TEXT,
    model       TEXT,
    backend     TEXT NOT NULL DEFAULT 'ollama',
    repo_id     TEXT REFERENCES repos(repo_id),  -- NULL: no repo; the next four are NULL too
    base_ref    TEXT,                     -- NULL: the repo's default branch
    max_rounds  INTEGER,                  -- caps max_retries (outcomes._retry_cap)
    stop_hook_policy TEXT,                -- JSON, gate_models.StopHookPolicy
    repo_node_id TEXT,                    -- the PC holding this run's branches
    removed_at  REAL,                     -- hidden and stopped by the operator (removal.py)
    fix_of      TEXT,                     -- the finished run this one corrects (fix_run.py)
    tools       TEXT NOT NULL DEFAULT '[]'  -- JSON list, the repo's choice when it was made (tools.py)
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id        TEXT PRIMARY KEY,
    topic          TEXT NOT NULL,
    payload        TEXT NOT NULL,
    stage          TEXT NOT NULL,
    status         TEXT NOT NULL,
    created_at     REAL NOT NULL,
    run_id         TEXT REFERENCES runs(run_id),
    role           TEXT,
    parent_task_id TEXT REFERENCES tasks(task_id),
    attempt        INTEGER NOT NULL DEFAULT 0,  -- number of times claimed
    verdict        TEXT,
    claimed_by     TEXT REFERENCES nodes(node_id),
    claimed_at     REAL,
    lease_id       TEXT,                        -- active lease only, else NULL
    failures       INTEGER NOT NULL DEFAULT 0,  -- rejected attempts (retry cap)
    provider_id    TEXT,                        -- NULL: a local worker runs it
    kind           TEXT,
    model          TEXT,
    backend        TEXT NOT NULL DEFAULT 'ollama',
    outages        INTEGER NOT NULL DEFAULT 0,  -- provider unavailable in a row
    not_before     REAL,                        -- cool-down after an outage
    repo_id        TEXT REFERENCES repos(repo_id), -- set only on tasks that change files
    worktree_path  TEXT,                        -- relative to the worker's worktrees root
    work_branch    TEXT,
    base_sha       TEXT,                        -- where work_branch starts; reported once
    allowed_files  TEXT,                        -- JSON array (file_scope.py); NULL: no limit
    dropped_by     TEXT,                        -- worker that vanished with it, until claimed (reassign.py)
    drops          INTEGER NOT NULL DEFAULT 0,  -- times its worker restarted while holding it
    no_worker_since REAL,                        -- since when no PC could take it
    tried          TEXT,                        -- JSON: list entries used up in this attempt (hierarchy.py)
    bug_step       TEXT                         -- 'test' or 'fix': half of a bug fix (bug_proof.py)
);

-- The authority on whether a lease is live; tasks.lease_id mirrors it.
CREATE TABLE IF NOT EXISTS leases (
    lease_id   TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL UNIQUE REFERENCES tasks(task_id),
    node_id    TEXT NOT NULL REFERENCES nodes(node_id),
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id  TEXT PRIMARY KEY,
    run_id       TEXT NOT NULL REFERENCES runs(run_id),
    task_id      TEXT REFERENCES tasks(task_id),
    node_id      TEXT REFERENCES nodes(node_id),
    role         TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'output',
    -- NOCASE: Windows treats names differing only in case as the same file.
    filename     TEXT NOT NULL COLLATE NOCASE,
    rel_path     TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- relative to the runs root
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes   INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    created_at   REAL NOT NULL
);

-- Cloud LLM providers. The key is only ever stored Fernet-encrypted.
CREATE TABLE IF NOT EXISTS providers (
    provider_id   TEXT PRIMARY KEY,
    label         TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN
                  ('gemini', 'groq', 'openrouter', 'openai_compat')),
    base_url      TEXT NOT NULL,
    default_model TEXT NOT NULL,
    api_key_enc   TEXT NOT NULL,
    key_hint      TEXT NOT NULL,              -- last 4 characters, for display
    allowed_roles TEXT NOT NULL DEFAULT '[]', -- JSON array
    enabled       INTEGER NOT NULL DEFAULT 1,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    free_only     INTEGER NOT NULL DEFAULT 0, -- OpenRouter: only ':free' / openrouter/free
    rpm           INTEGER,                    -- requests per minute; NULL = per-kind default
    daily_requests INTEGER,                   -- in 24 hours; NULL = no limit (allowance.py)
    daily_tokens  INTEGER
);

-- Append-only record of each stage change (source 'stage') and each progress report
-- a worker sends (source 'report'). branch / base_sha are metadata the worker reports;
-- the coordinator never runs git. The triggers below refuse UPDATE and DELETE.
CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    task_id       TEXT NOT NULL REFERENCES tasks(task_id),
    sub_loop_id   TEXT NOT NULL,
    attempt       INTEGER NOT NULL,
    stage         TEXT,                       -- last completed stage (NULL: none yet)
    verdict       TEXT,
    role          TEXT,
    node_id       TEXT,
    source        TEXT NOT NULL CHECK (source IN ('stage', 'report')),
    branch        TEXT,
    base_sha      TEXT,
    artifact_refs TEXT NOT NULL DEFAULT '[]', -- JSON array of artifact_ids
    open_blockers TEXT NOT NULL DEFAULT '[]',
    next_action   TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL
);

CREATE TRIGGER IF NOT EXISTS checkpoints_no_update BEFORE UPDATE ON checkpoints
BEGIN
    SELECT RAISE(ABORT, 'checkpoints are append-only');
END;

CREATE TRIGGER IF NOT EXISTS checkpoints_no_delete BEFORE DELETE ON checkpoints
BEGIN
    SELECT RAISE(ABORT, 'checkpoints are append-only');
END;

-- Things only the operator can settle. At most one open item per run, trigger and ref.
CREATE TABLE IF NOT EXISTS action_items (
    action_id   TEXT PRIMARY KEY,
    run_id      TEXT REFERENCES runs(run_id),
    trigger     TEXT NOT NULL CHECK (trigger IN ('reenter_key', 'node_offline_mid_loop',
                'schema_needs_approval', 'retries_exhausted',
                'repo_setup_suggested', 'review_blocked')),
    ref         TEXT NOT NULL DEFAULT '',     -- task_id, or provider_id for reenter_key
    detail      TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at  REAL NOT NULL,
    resolved_at REAL
);

-- A reviewer's BLOCK that the operator overruled (overrides.py). Append-only, like checkpoints.
CREATE TABLE IF NOT EXISTS review_overrides (
    override_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT NOT NULL REFERENCES runs(run_id),
    task_id      TEXT NOT NULL REFERENCES tasks(task_id),  -- the review
    work_task_id TEXT NOT NULL REFERENCES tasks(task_id),  -- what it reviewed
    role         TEXT,
    attempt      INTEGER NOT NULL,           -- of the review; a later attempt is judged afresh
    reason       TEXT NOT NULL,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_overrides_run ON review_overrides(run_id, override_id);
CREATE TRIGGER IF NOT EXISTS review_overrides_no_update BEFORE UPDATE ON review_overrides
BEGIN
    SELECT RAISE(ABORT, 'review_overrides is append-only');
END;
CREATE TRIGGER IF NOT EXISTS review_overrides_no_delete BEFORE DELETE ON review_overrides
BEGIN
    SELECT RAISE(ABORT, 'review_overrides is append-only');
END;

-- What the operator was told about action items, and whether it was read. Pruned in code.
CREATE TABLE IF NOT EXISTS notifications (
    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('action_opened', 'action_resolved')),
    action_id   TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    run_id      TEXT,
    detail      TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    read_at     REAL
);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(read_at, notification_id);

-- What each model call cost, one row per task attempt. Counts and timings only; NULL means
-- the backend did not report it. Pruned in code. Never read by routing.
CREATE TABLE IF NOT EXISTS token_usage (
    usage_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id          TEXT NOT NULL REFERENCES tasks(task_id),
    attempt          INTEGER NOT NULL,
    run_id           TEXT,
    node_id          TEXT NOT NULL,            -- coordinator-cloud for cloud calls
    provider_id      TEXT,                     -- NULL: a local worker ran it
    backend          TEXT NOT NULL,
    model            TEXT,
    input_tokens     INTEGER,
    output_tokens    INTEGER,
    duration_seconds REAL,
    duration_source  TEXT CHECK (duration_source IN ('backend', 'wall')),
    prompt_seconds   REAL,                     -- reading the prompt; never part of the rate
    created_at       REAL NOT NULL,            -- when the call finished, coordinator clock
    UNIQUE (task_id, attempt)
);
CREATE INDEX IF NOT EXISTS idx_token_usage_time ON token_usage(created_at);

CREATE TABLE IF NOT EXISTS events (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts   REAL NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL
);

-- IFNULL because NULLs never collide in a UNIQUE index (uploads without a task).
CREATE UNIQUE INDEX IF NOT EXISTS idx_artifacts_identity
    ON artifacts(run_id, IFNULL(task_id, ''), kind, filename);
CREATE INDEX IF NOT EXISTS idx_tasks_claim ON tasks(status, created_at, role);
CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at);
CREATE INDEX IF NOT EXISTS idx_checkpoints_run ON checkpoints(run_id, checkpoint_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_actions_open
    ON action_items(IFNULL(run_id, ''), trigger, ref) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_actions_status ON action_items(status, created_at);
