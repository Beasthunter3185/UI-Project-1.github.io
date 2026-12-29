"""Node registration, heartbeat, compute toggle, roles and listing."""

from fastapi import APIRouter, Request

from .. import leases, node_load, overnight, reassign, usage_store
from ..routing import CLOUD_NODE
from ..models import (ComputeRequest, HeartbeatRequest, HeartbeatResponse, Node, OvernightRequest,
                      RegisterRequest, RolesUpdate)
from .common import DASHBOARD, WORKER, tx

router = APIRouter()


def _external(node_id: str) -> str:
    if node_id == CLOUD_NODE:  # Internal to the coordinator.
        raise leases.NotFound("unknown node")
    return node_id


@router.post("/nodes/register", response_model=Node, dependencies=WORKER)
def register(body: RegisterRequest, request: Request):
    with tx(request) as conn:
        return leases.register(conn, **body.model_dump())


@router.get("/nodes", response_model=list[usage_store.NodeTelemetry], dependencies=DASHBOARD)
def list_nodes(request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        found = usage_store.nodes(conn)
    for node in found:
        node.live = request.app.state.live.read(node.node_id)
    return found


@router.post("/nodes/{node_id}/heartbeat", response_model=HeartbeatResponse,
             dependencies=WORKER)
def heartbeat(node_id: str, body: HeartbeatRequest, request: Request):
    with tx(request) as conn:
        overnight.resume(conn, _external(node_id))
        enabled, active = leases.heartbeat(conn, _external(node_id), **body.model_dump(exclude={"load"}))
        node_load.save(conn, node_id, body.load)
    return HeartbeatResponse(compute_enabled=enabled, active_lease_ids=active, accepts=["load", "without_model"])


@router.post("/nodes/{node_id}/compute", response_model=Node, dependencies=DASHBOARD)
def set_compute(node_id: str, body: ComputeRequest, request: Request):
    with tx(request) as conn:
        return leases.set_compute(conn, _external(node_id), body.enabled)


@router.post("/nodes/{node_id}/overnight", response_model=Node, dependencies=DASHBOARD)
def set_overnight(node_id: str, body: OvernightRequest, request: Request):
    """Let this PC turn compute on again after a restart, for some hours."""
    with tx(request) as conn:
        return overnight.allow(conn, _external(node_id), body.hours)


@router.get("/nodes/waiting", response_model=list[reassign.Waiting], dependencies=DASHBOARD)
def waiting(request: Request):
    """Queued work that no PC can take now, and whether it will move to a cloud model."""
    with tx(request) as conn:
        return reassign.waiting(conn, request.app.state.limits.cooling(conn))


@router.patch("/nodes/{node_id}/roles", response_model=Node, dependencies=DASHBOARD)
def set_roles(node_id: str, body: RolesUpdate, request: Request):
    with tx(request) as conn:
        return leases.update_roles(conn, _external(node_id), body.roles)
