"""Lets a PC go back to work after a restart, inside hours the operator set.

Registering always leaves compute off. If the operator allowed it until a certain time, the
first heartbeat after that turns compute on again. Turning compute off ends the permission
(leases.set_compute). Functions take a connection inside Database.transaction().
"""

import time

from . import leases
from .db import add_event
from .errors import LeaseError
from .models import Node

MAX_HOURS = 24


def allow(conn, node_id: str, hours: float) -> Node:
    """0 ends it. It does not switch compute off, now or when the time is over."""
    if hours and not leases.get_node(conn, node_id).compute_enabled:
        raise LeaseError("turn compute on first")
    conn.execute("UPDATE nodes SET resume_until = ? WHERE node_id = ?",
                 (time.time() + hours * 3600 if hours else None, node_id))
    add_event(conn, "node.overnight", node_id=node_id, hours=hours)
    return leases.get_node(conn, node_id)


def resume(conn, node_id: str) -> None:
    """On every heartbeat. A worker that was stopped sends none, so it stays off."""
    node = leases.get_node(conn, node_id)
    if not node.compute_enabled and (node.resume_until or 0) > time.time():
        leases.set_compute(conn, node_id, True)
