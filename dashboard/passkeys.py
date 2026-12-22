"""Passkeys and one-time setup codes, in a small database of the dashboard's own.

Holds public keys only. The private part of a passkey never leaves the user's device.
"""

import hashlib
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

CODE_SECONDS, CODE_TRIES = 600, 5
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # No 0/O or 1/I/L.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS passkeys (
    credential_id TEXT PRIMARY KEY, user TEXT NOT NULL, label TEXT NOT NULL, public_key BLOB NOT NULL,
    sign_count INTEGER NOT NULL, created_at REAL NOT NULL, last_used_at REAL);
CREATE TABLE IF NOT EXISTS setup_code (  -- At most one row; only a hash is kept.
    only_row INTEGER PRIMARY KEY CHECK (only_row = 1), hash TEXT NOT NULL,
    expires_at REAL NOT NULL, tries_left INTEGER NOT NULL);
"""


def _hash(code: str) -> str:
    return hashlib.sha256("".join(c for c in code.upper() if c.isalnum()).encode()).hexdigest()


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as conn:
            conn.executescript(_SCHEMA)

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _run(self, sql: str, *values) -> tuple[list[dict], int]:
        with closing(self._open()) as conn:
            cursor = conn.execute(sql, values)
            return [dict(r) for r in cursor.fetchall()], cursor.rowcount

    def of_user(self, user: str) -> list[dict]:
        return self._run("SELECT * FROM passkeys WHERE user = ? ORDER BY created_at", user)[0]

    def find(self, credential_id: str, user: str) -> dict | None:
        rows = self._run("SELECT * FROM passkeys WHERE credential_id = ? AND user = ?", credential_id, user)[0]
        return rows[0] if rows else None

    def add(self, credential_id: str, user: str, label: str, public_key: bytes, sign_count: int) -> None:
        self._run("INSERT INTO passkeys VALUES (?, ?, ?, ?, ?, ?, NULL)",
                  credential_id, user, label, public_key, sign_count, time.time())

    def used(self, credential_id: str, sign_count: int) -> None:
        self._run("UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE credential_id = ?",
                  sign_count, time.time(), credential_id)

    def remove(self, credential_id: str, user: str) -> bool:
        return self._run("DELETE FROM passkeys WHERE credential_id = ? AND user = ?", credential_id, user)[1] == 1

    def reset(self) -> int:
        self._run("DELETE FROM setup_code")
        return self._run("DELETE FROM passkeys")[1]

    def new_code(self) -> str:
        """Replaces any earlier code. Shown once; only its hash is stored."""
        code = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        self._run("INSERT OR REPLACE INTO setup_code VALUES (1, ?, ?, ?)",
                  _hash(code), time.time() + CODE_SECONDS, CODE_TRIES)
        return f"{code[:5]}-{code[5:]}"

    def code_ok(self, code: str) -> bool:
        """Every try counts, in one statement, so parallel guesses cannot get extra ones."""
        rows = self._run("UPDATE setup_code SET tries_left = tries_left - 1 "
                         "WHERE tries_left > 0 AND expires_at > ? RETURNING hash", time.time())[0]
        return bool(rows) and secrets.compare_digest(rows[0]["hash"], _hash(code))

    def spend_code(self, code: str) -> bool:
        """True once. Called when the passkey it allowed has been checked."""
        return self._run("DELETE FROM setup_code WHERE hash = ? AND expires_at > ?", _hash(code), time.time())[1] == 1
