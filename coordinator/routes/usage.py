"""Token usage reports from workers."""

from fastapi import APIRouter, Request, Response

from .. import leases, usage_store
from ..models import LiveReport
from ..usage import Usage, UsageReport
from .common import WORKER, tx

router = APIRouter()


@router.post("/tasks/{task_id}/usage", status_code=204, dependencies=WORKER)
def report_usage(task_id: str, body: UsageReport, request: Request):
    """Optional: older workers never call this, and their rate simply stays null."""
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
        usage = Usage(**body.model_dump(include=set(Usage.model_fields)))
        usage_store.record(conn, leases.get_task(conn, task_id), body.node_id, usage)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/live", status_code=204, dependencies=WORKER)
def report_live(task_id: str, body: LiveReport, request: Request):
    """Progress while a model is still writing. Optional, kept in memory, no text."""
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
    request.app.state.live.record(body.node_id, body.pieces, body.seconds)
    return Response(status_code=204)
