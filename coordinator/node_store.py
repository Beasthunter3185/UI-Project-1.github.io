"""Reads node rows into models. State changes are in leases.py."""

import json
import sqlite3
import time

from . import db, node_load, routing
from .errors import NotFound
from .models import NODE_ONLINE_TTL_SECONDS, Node, NodeStatus


def _node(conn: sqlite3.Connection, row: sqlite3.Row) -> Node:
    roles = db.role_rows(conn, row["node_id"])
    return Node(**{**dict(row), "hardware": json.loads(row["hardware"])},
                roles=[r["role"] for r in roles],
                declared_roles=[r["role"] for r in roles if r["declared"]],
                approved_roles=[r["role"] for r in roles if r["approved"]])


def get_node(conn: sqlite3.Connection, node_id: str) -> Node:
    row = db.node_row(conn, node_id)
    if row is None:
        raise NotFound("unknown node")
    return _node(conn, row)


def list_nodes(conn: sqlite3.Connection) -> list[NodeStatus]:
    cutoff = time.time() - NODE_ONLINE_TTL_SECONDS
    # Lazy: enroll builds on leases, which builds on this module.
    from .enroll import access, hidden
    tokens, gone = access(conn), hidden(conn)
    paired = dict(conn.execute("SELECT node_id, created_at FROM node_tokens").fetchall())
    return [NodeStatus(**_node(conn, row).model_dump(), online=row["last_seen"] > cutoff,
                       access=tokens.get(row["node_id"], "shared"),
                       seen_at=max(row["last_seen"], row["registered_at"] or 0, paired.get(row["node_id"], 0)),
                       load=node_load.read(row["load"]) if row["last_seen"] > cutoff else None)
            for row in db.node_rows(conn) if row["node_id"] != routing.CLOUD_NODE
            and row["node_id"] not in gone]


def gpu_vram(hardware: dict) -> int | None:
    """Largest GPU in the hardware profile; the dict is free-form, so be lenient."""
    gpus = hardware.get("gpus")
    sizes = [g.get("vram_mb") for g in gpus if isinstance(g, dict)] if isinstance(
        gpus, list) else []
    return max((size for size in sizes if isinstance(size, int)), default=None)
