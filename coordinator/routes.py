"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter, Depends, Request

from . import leases
from .auth import require_any, require_dashboard, require_worker
from .models import (AdvanceRequest, ClaimRequest, ClaimResponse, ComputeRequest,
                     FailRequest, HeartbeatRequest, HeartbeatResponse, Node,
                     RegisterRequest, Task, TaskCreate)

router = APIRouter()
WORKER = [Depends(require_worker)]
DASHBOARD = [Depends(require_dashboard)]
ANY_ROLE = [Depends(require_any)]


def _tx(request: Request):
    return request.app.state.db.transaction()


@router.post("/nodes/register", response_model=Node,
             dependencies=WORKER)
def register(body: RegisterRequest, request: Request):
    with _tx(request) as conn:
        return leases.register(conn, body.node_id, body.hardware)


@router.post("/nodes/{node_id}/heartbeat", response_model=HeartbeatResponse,
             dependencies=WORKER)
def heartbeat(node_id: str, body: HeartbeatRequest, request: Request):
    with _tx(request) as conn:
        enabled, active = leases.heartbeat(conn, node_id, body.lease_ids)
    return HeartbeatResponse(compute_enabled=enabled, active_lease_ids=active)


@router.post("/nodes/{node_id}/compute", response_model=Node,
             dependencies=DASHBOARD)
def set_compute(node_id: str, body: ComputeRequest, request: Request):
    with _tx(request) as conn:
        return leases.set_compute(conn, node_id, body.enabled)


@router.post("/tasks", response_model=Task, status_code=201,
             dependencies=DASHBOARD)
def create_task(body: TaskCreate, request: Request):
    with _tx(request) as conn:
        return leases.create_task(conn, body.topic, body.payload)


@router.post("/tasks/claim", response_model=ClaimResponse,
             dependencies=WORKER)
def claim(body: ClaimRequest, request: Request):
    with _tx(request) as conn:
        task, lease = leases.claim(conn, body.node_id)
    return ClaimResponse(task=task, lease=lease)


@router.get("/tasks/{task_id}", response_model=Task,
             dependencies=ANY_ROLE)
def read_task(task_id: str, request: Request):
    with _tx(request) as conn:
        leases.expire_stale(conn)
        return leases.get_task(conn, task_id)


@router.post("/tasks/{task_id}/advance", response_model=Task,
             dependencies=WORKER)
def advance(task_id: str, body: AdvanceRequest, request: Request):
    with _tx(request) as conn:
        return leases.advance(conn, task_id, body.node_id, body.lease_id, body.to_stage)


@router.post("/tasks/{task_id}/fail", response_model=Task,
             dependencies=WORKER)
def fail(task_id: str, body: FailRequest, request: Request):
    with _tx(request) as conn:
        return leases.fail(conn, task_id, body.node_id, body.lease_id, body.reason)
