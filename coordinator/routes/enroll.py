"""Adding and shutting out PCs. The first three routes need no token: a new PC has none yet."""

from fastapi import APIRouter, Request, Response

from .. import enroll
from ..enroll import Approval, EnrollRequest, EnrollStatus, Pending
from .common import DASHBOARD, tx
from .nodes import _external

router = APIRouter()


@router.get("/enroll/about")
def about():
    """Lets the setup recognise a coordinator among the machines on the network."""
    return {"app": "agent-coordinator"}


@router.post("/enroll", response_model=EnrollStatus, status_code=201)
def ask(body: EnrollRequest, request: Request):
    with tx(request) as conn:
        return enroll.ask(conn, body, request.client.host if request.client else None)


@router.get("/enroll/{request_id}/status", response_model=EnrollStatus)
def status(request_id: str, request: Request):
    with tx(request) as conn:
        return enroll.status(conn, request_id)


@router.get("/enroll", response_model=list[Pending], dependencies=DASHBOARD)
def pending(request: Request):
    with tx(request) as conn:
        return enroll.pending(conn)


@router.post("/enroll/{request_id}/approve", status_code=204, dependencies=DASHBOARD)
def approve(request_id: str, body: Approval, request: Request):
    with tx(request) as conn:
        enroll.approve(conn, request_id, body.roles)
    return Response(status_code=204)


@router.post("/enroll/{request_id}/reject", status_code=204, dependencies=DASHBOARD)
def reject(request_id: str, request: Request):
    with tx(request) as conn:
        enroll.reject(conn, request_id)
    return Response(status_code=204)


@router.post("/nodes/{node_id}/withdraw", status_code=204, dependencies=DASHBOARD)
def withdraw(node_id: str, request: Request):
    with tx(request) as conn:
        enroll.withdraw(conn, _external(node_id))
    return Response(status_code=204)


@router.post("/nodes/{node_id}/remove", status_code=204, dependencies=DASHBOARD)
def remove(node_id: str, request: Request):
    with tx(request) as conn:
        enroll.remove(conn, _external(node_id))
    return Response(status_code=204)
