"""Adding a PC: it asks, both screens show the same code, the operator approves.

Asking needs no token, so everything about it is limited: few open requests, a short life, and
nothing in the reply worth having. The PC's token is never sent here, only its SHA-256.
Functions take a connection inside Database.transaction().
"""

import hashlib
import json
import time
import uuid
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from . import db, leases
from .errors import LeaseError, NotFound
from .names import Roles
from .models import NODE_ONLINE_TTL_SECONDS, WorkerNodeId

EXPIRE_SECONDS, MAX_OPEN = 900, 5
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # No 0/O or 1/I/L.
NodeName = Annotated[WorkerNodeId, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]


class EnrollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: NodeName
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    hardware: dict[str, Any] = Field(default_factory=dict)

    @field_validator("hardware")
    @classmethod
    def _small(cls, value):
        if len(json.dumps(value)) > 8000:
            raise ValueError("hardware is too large")
        return value


class EnrollStatus(BaseModel):
    request_id: str
    status: str


class Pending(BaseModel):
    request_id: str
    node_id: str
    code: str  # Must equal the one on the PC's screen.
    hardware: dict[str, Any]
    address: str | None
    created_at: float
    replaces: bool  # A PC with this name exists; approving gives its place to this one.


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: Roles


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def pairing_code(request_id: str, token_hash: str) -> str:
    """Shown on both screens. request_id is chosen here, so nobody can search for a token whose
    code matches one they have seen."""
    number = int.from_bytes(hashlib.sha256(f"{request_id}:{token_hash}".encode()).digest()[:8], "big")
    letters = []
    for _ in range(8):
        number, index = divmod(number, len(_ALPHABET))
        letters.append(_ALPHABET[index])
    return "".join(letters[:4]) + "-" + "".join(letters[4:])


def _expire(conn) -> None:
    now = time.time()
    conn.execute("UPDATE enrollments SET status = 'expired', decided_at = ? WHERE status = 'pending' "
                 "AND created_at < ?", (now, now - EXPIRE_SECONDS))
    conn.execute("DELETE FROM enrollments WHERE created_at < ?", (now - 30 * 86400,))


def ask(conn, body: EnrollRequest, address: str | None) -> EnrollStatus:
    _expire(conn)
    # Asking again from the same PC replaces its earlier request.
    conn.execute("UPDATE enrollments SET status = 'expired', decided_at = ? WHERE status = 'pending' "
                 "AND node_id = ? AND address IS ?", (time.time(), body.node_id, address))
    if conn.execute("SELECT COUNT(*) FROM enrollments WHERE status = 'pending'").fetchone()[0] >= MAX_OPEN:
        raise LeaseError("too many PCs are waiting for approval; decide about those first")
    if conn.execute("SELECT 1 FROM node_tokens WHERE token_hash = ?", (body.token_hash,)).fetchone():
        raise LeaseError("make a new token for each request")
    request_id = uuid.uuid4().hex
    db._insert(conn, "enrollments", {
        "request_id": request_id, "node_id": body.node_id, "token_hash": body.token_hash,
        "hardware": json.dumps(body.hardware), "address": address, "status": "pending",
        "created_at": time.time()})
    db.add_event(conn, "enroll.requested", node_id=body.node_id)
    return EnrollStatus(request_id=request_id, status="pending")


def _row(conn, request_id: str):
    _expire(conn)
    row = conn.execute("SELECT * FROM enrollments WHERE request_id = ?", (request_id,)).fetchone()
    if row is None:
        raise NotFound("unknown request")
    return row


def status(conn, request_id: str) -> EnrollStatus:
    return EnrollStatus(request_id=request_id, status=_row(conn, request_id)["status"])


def pending(conn) -> list[Pending]:
    _expire(conn)
    rows = conn.execute("SELECT * FROM enrollments WHERE status = 'pending' ORDER BY created_at").fetchall()
    return [Pending(**{**dict(r), "hardware": json.loads(r["hardware"])},
                    code=pairing_code(r["request_id"], r["token_hash"]),
                    replaces=db.node_row(conn, r["node_id"]) is not None) for r in rows]


def _decide(conn, request_id: str, outcome: str):
    row = _row(conn, request_id)
    if row["status"] != "pending":
        raise LeaseError(f"this request is already {row['status']}")
    conn.execute("UPDATE enrollments SET status = ?, decided_at = ? WHERE request_id = ?",
                 (outcome, time.time(), request_id))
    db.add_event(conn, f"enroll.{outcome}", node_id=row["node_id"])
    return row


def approve(conn, request_id: str, roles: list[str]) -> None:
    """The PC may now connect. Compute stays off until the operator turns it on."""
    row = _decide(conn, request_id, "approved")
    conn.execute("INSERT INTO node_tokens VALUES (?, ?, ?, NULL) ON CONFLICT(node_id) DO UPDATE SET "
                 "token_hash = excluded.token_hash, created_at = excluded.created_at, revoked_at = NULL",
                 (row["node_id"], row["token_hash"], time.time()))
    leases.register(conn, row["node_id"], json.loads(row["hardware"]))
    # Only a PC that has connected counts as online.
    conn.execute("UPDATE nodes SET last_seen = 0 WHERE node_id = ?", (row["node_id"],))
    leases.update_roles(conn, row["node_id"], roles)


def reject(conn, request_id: str) -> None:
    _decide(conn, request_id, "rejected")


def withdraw(conn, node_id: str) -> None:
    """Shut one PC out. Its running work goes back in the queue."""
    leases.set_compute(conn, node_id, False)
    now = time.time()
    # A PC on the shared token gets a row nobody has the token for, which shuts that out too.
    conn.execute("INSERT INTO node_tokens VALUES (?, ?, ?, ?) ON CONFLICT(node_id) DO UPDATE SET "
                 "revoked_at = excluded.revoked_at", (node_id, "none:" + uuid.uuid4().hex, now, now))
    db.add_event(conn, "node.withdrawn", node_id=node_id)


def remove(conn, node_id: str) -> None:
    """Shut a PC out and hide it. Its history stays; joining again brings it back."""
    row = db.node_row(conn, node_id)
    if row is None:
        raise leases.NotFound("unknown node")
    if (access(conn).get(node_id) not in ("withdrawn", "removed")
            and row["last_seen"] > time.time() - NODE_ONLINE_TTL_SECONDS):
        raise leases.LeaseError("this PC is online; shut it out or close its worker first")
    withdraw(conn, node_id)
    # No token hashes to this, so it opens nothing; the prefix is what hides the node.
    conn.execute("UPDATE node_tokens SET token_hash = ? WHERE node_id = ?",
                 ("removed:" + uuid.uuid4().hex, node_id))
    db.add_event(conn, "node.removed", node_id=node_id)


def access(conn) -> dict[str, str]:
    """node_id -> own, withdrawn or removed. A node that is missing here uses the shared token."""
    return {r["node_id"]: ("removed" if r["token_hash"].startswith("removed:") else
                           "withdrawn" if r["revoked_at"] else "own")
            for r in conn.execute("SELECT node_id, token_hash, revoked_at FROM node_tokens")}


def node_of(conn, token: str) -> str | None:
    row = conn.execute("SELECT node_id FROM node_tokens WHERE token_hash = ? AND revoked_at IS NULL",
                       (hash_token(token),)).fetchone()
    return row["node_id"] if row else None
