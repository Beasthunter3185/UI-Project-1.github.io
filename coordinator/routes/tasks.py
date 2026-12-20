"""Task creation, claiming and stage updates."""

from fastapi import APIRouter, Request

from .. import leases
from ..models import (AdvanceRequest, ClaimRequest, ClaimResponse, FailRequest, Task,
                      TaskCreate)
from .common import ANY_ROLE, DASHBOARD, WORKER, tx

router = APIRouter()


@router.post("/tasks", response_model=Task, status_code=201, dependencies=DASHBOARD)
def create_task(body: TaskCreate, request: Request):
    with tx(request) as conn:
        return leases.create_task(conn, **body.model_dump())


@router.post("/tasks/claim", response_model=ClaimResponse, dependencies=WORKER)
def claim(body: ClaimRequest, request: Request):
    with tx(request) as conn:
        task, lease = leases.claim(conn, body.node_id)
    return ClaimResponse(task=task, lease=lease)


@router.get("/tasks/{task_id}", response_model=Task, dependencies=ANY_ROLE)
def read_task(task_id: str, request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        return leases.get_task(conn, task_id)


@router.post("/tasks/{task_id}/advance", response_model=Task, dependencies=WORKER)
def advance(task_id: str, body: AdvanceRequest, request: Request):
    with tx(request) as conn:
        return leases.advance(conn, task_id, body.node_id, body.lease_id, body.to_stage)


@router.post("/tasks/{task_id}/fail", response_model=Task, dependencies=WORKER)
def fail(task_id: str, body: FailRequest, request: Request):
    with tx(request) as conn:
        return leases.fail(conn, task_id, body.node_id, body.lease_id, body.reason)
