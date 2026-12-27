-- What a cloud model did with the fixed reviews of model_check.py (schema version 25). Idempotent.
-- Results only: never a prompt, an answer or a key.
CREATE TABLE IF NOT EXISTS model_checks (
    provider_id TEXT NOT NULL REFERENCES providers(provider_id) ON DELETE CASCADE,
    model       TEXT NOT NULL,
    base_url    TEXT NOT NULL,           -- a result counts only for the address it was made at
    status      TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
    reason      TEXT NOT NULL DEFAULT '',
    seconds     REAL,
    max_chars   INTEGER,                 -- the longest prompt it reviewed correctly
    checked_at  REAL NOT NULL,
    PRIMARY KEY (provider_id, model)
);

-- Requests and tokens per provider and hour since 1970 (allowance.py, version 26).
CREATE TABLE IF NOT EXISTS provider_hours (
    provider_id TEXT NOT NULL REFERENCES providers(provider_id) ON DELETE CASCADE,
    hour        INTEGER NOT NULL,
    requests    INTEGER NOT NULL DEFAULT 0,
    tokens      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider_id, hour)
);
