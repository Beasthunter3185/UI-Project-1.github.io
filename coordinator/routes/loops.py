"""Action items, checkpoints and worker progress reports."""

from fastapi import APIRouter, Query, Request, Response

from .. import actions, checkpoints, db, fanout, leases, repos
from ..loop_schema import ActionItem, ProgressRequest, Trigger
from .common import DASHBOARD, WORKER, tx

router = APIRouter()


@router.get("/action-items", response_model=list[ActionItem], dependencies=DASHBOARD)
def list_action_items(request: Request, status: str | None = Query("open", pattern="^(open|resolved)$"),
                      run_id: str | None = None):
    """The "needs you" list. status=open by default."""
    with tx(request) as conn:
        return actions.list_items(conn, status, run_id)


@router.post("/action-items/{action_id}/resolve", status_code=204, dependencies=DASHBOARD)
def resolve_action_item(action_id: str, request: Request):
    """Dismiss an item. Idempotent. This does not unblock a run: use /runs/{id}/unblock."""
    with tx(request) as conn:
        if not actions.exists(conn, action_id):
            raise leases.NotFound("unknown action item")
        held = actions.open_trigger(conn, action_id)
        # Only an item backed by a pending schema is protected; an orphan can be dismissed.
        if held and held[0] == Trigger.SCHEMA_APPROVAL and held[1] and \
                fanout.status(conn, held[1]) == "pending":
            raise leases.LeaseError("a loop schema is approved or rejected, not dismissed: use "
                                    "/runs/{id}/loop-schema/approve or /reject")
        actions.resolve_one(conn, action_id)
    return Response(status_code=204)


@router.get("/runs/{run_id}/checkpoints", dependencies=DASHBOARD)
def list_checkpoints(run_id: str, request: Request):
    with tx(request) as conn:
        if db.run_row(conn, run_id) is None:
            raise leases.NotFound("unknown run")
        return checkpoints.for_run(conn, run_id)


@router.post("/tasks/{task_id}/progress", dependencies=WORKER)
def report_progress(task_id: str, body: ProgressRequest, request: Request):
    """The worker reports its own git branch and base SHA; the coordinator only stores them."""
    report = body.report
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
        task = leases.get_task(conn, task_id)
        if (task.run_id != report.run_id or report.attempt != task.attempt
                or report.sub_loop_id != checkpoints.sub_loop_of(task)):
            raise leases.LeaseError("report does not match this task's run, sub-loop or attempt")
        repos.record_base(conn, task, report.branch, report.base_sha)
        return {"checkpoint_id": checkpoints.record_report(conn, task, body.node_id, report)}
