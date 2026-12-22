-- Adding a PC without copying a token (schema version 20). Idempotent.
-- The PC makes its own token and sends only its SHA-256.
CREATE TABLE IF NOT EXISTS enrollments (
    request_id TEXT PRIMARY KEY,
    node_id    TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    hardware   TEXT NOT NULL,
    address    TEXT,                 -- where the request came from
    status     TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE INDEX IF NOT EXISTS idx_enrollments ON enrollments(status, created_at);

-- A node listed here may use only its own token, never the shared one, even after withdrawal.
CREATE TABLE IF NOT EXISTS node_tokens (
    node_id    TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    revoked_at REAL
);
