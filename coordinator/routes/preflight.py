"""The baseline report from a worker and the "before it starts" list for the dashboard."""

from fastapi import APIRouter, Request, Response

from .. import baseline, ingest, leases, preflight
from ..baseline_models import BaselineReport
from .common import DASHBOARD, WORKER, tx

router = APIRouter()


@router.post("/tasks/{task_id}/baseline", status_code=204, dependencies=WORKER)
def report_baseline(task_id: str, body: BaselineReport, request: Request):
    """Optional: older workers never call this, and the list simply has no test results."""
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
        baseline.record(conn, leases.get_task(conn, task_id), body)
    return Response(status_code=204)


@router.get("/runs/{run_id}/preflight", response_model=list[preflight.PreflightItem], dependencies=DASHBOARD)
def read_preflight(run_id: str, request: Request):
    with tx(request) as conn:
        ingest.get_run(conn, run_id)  # 404 for an unknown run.
        found = preflight.facts(conn, run_id)
    return preflight.items(found)  # After the transaction: GitHub may take a few seconds.
