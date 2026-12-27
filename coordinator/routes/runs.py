"""Runs and their artifacts.

Uploads send the file as the raw request body (no multipart dependency). A worker
must also prove a live lease with X-Task-Id, X-Node-Id and X-Lease-Id.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from .. import artifacts, closing_report, db, fix_run, ingest, leases, outcomes, overrides, removal, routing, run_create, run_lists, run_story
from ..auth import require_any
from ..models import AcceptReview, Artifact, Run, RunCreate, RunDetail, RunIds, RunStage, UnblockRequest
from .common import DASHBOARD, tx

router = APIRouter()


@router.post("/runs", response_model=Run, status_code=201, dependencies=DASHBOARD)
def create_run(body: RunCreate, request: Request):
    return run_create.create(request.app.state, body)


@router.get("/runs", response_model=list[Run], dependencies=DASHBOARD)
def list_runs(request: Request, limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0), stage: RunStage | None = None,
              removed: bool = False):
    """Newest first. Removed runs are listed only with removed=true."""
    with tx(request) as conn:
        return [Run.from_row(row) for row in db.run_rows(conn, limit, offset, stage, removed)]


@router.get("/runs/overview", response_model=run_lists.Overview, dependencies=DASHBOARD)
def run_overview(request: Request, more: int = Query(0, ge=0, le=100_000)):
    """The dashboard's run list: every unfinished run, and the newest finished ones."""
    with tx(request) as conn:
        return run_lists.overview(conn, more)


@router.post("/runs/remove", status_code=204, dependencies=DASHBOARD)
def remove_runs(body: RunIds, request: Request):
    """Stop and hide these runs. All or none: an unknown id changes nothing."""
    with tx(request) as conn:
        for run_id in body.run_ids:
            removal.remove(conn, run_id)
    return Response(status_code=204)


@router.post("/runs/restore", status_code=204, dependencies=DASHBOARD)
def restore_runs(body: RunIds, request: Request):
    with tx(request) as conn:
        for run_id in body.run_ids:
            removal.restore(conn, run_id)
    return Response(status_code=204)


class RunView(RunDetail):
    """What the dashboard shows of one run."""

    blocked_reviews: list[overrides.BlockedReview]  # May be accepted anyway.
    accepted_reviews: list[overrides.AcceptedReview]


@router.get("/runs/{run_id}", response_model=RunView, dependencies=DASHBOARD)
def read_run(run_id: str, request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        run = ingest.get_run(conn, run_id)
        tasks = [leases.to_task(row) for row in db.task_rows_for_run(conn, run_id)]
        return RunView(
            **run.model_dump(), tasks=tasks,
            blocked_reviews=overrides.blocked(conn, db.run_row(conn, run_id), tasks),
            accepted_reviews=overrides.accepted(conn, run_id),
            artifacts=[Artifact(**dict(r)) for r in db.artifact_rows_for_run(conn, run_id)])


@router.get("/runs/{run_id}/story", response_model=run_story.RunStory, dependencies=DASHBOARD)
def read_story(run_id: str, request: Request):
    """What happened in the run, in order and in plain words, and where it stopped."""
    with tx(request) as conn:
        ingest.get_run(conn, run_id)  # 404 for an unknown run.
        return run_story.tell(conn, run_id)


@router.get("/runs/{run_id}/report", response_model=closing_report.Report | None, dependencies=DASHBOARD)
def read_report(run_id: str, request: Request):
    """The closing report. null while the run is not finished."""
    with tx(request) as conn:
        ingest.get_run(conn, run_id)
        return closing_report.write(conn, request.app.state.runs_root, run_id)


@router.post("/runs/{run_id}/fix", response_model=Run, status_code=201, dependencies=DASHBOARD)
def fix(run_id: str, body: fix_run.FixRequest, request: Request):
    """A new run that corrects a finished one. Needs a passkey behind sign-in: it may run code."""
    state = request.app.state
    with tx(request) as conn:
        wanted = fix_run.request(conn, state.runs_root, run_id, body.text, body.chain_reviews)
    return run_create.create(state, wanted, after=lambda conn, run: fix_run.attach(conn, run.run_id, run_id))


@router.post("/runs/{run_id}/unblock", response_model=Run, dependencies=DASHBOARD)
def unblock_run(run_id: str, body: UnblockRequest, request: Request):
    with tx(request) as conn:
        removal.require_present(conn, run_id)
        outcomes.unblock(conn, run_id, body.note, body.add_retries)
        return ingest.get_run(conn, run_id)


@router.post("/runs/{run_id}/accept-review", response_model=Run, dependencies=DASHBOARD)
def accept_review(run_id: str, body: AcceptReview, request: Request):
    """Overrule a reviewer's BLOCK. Behind sign-in this needs a passkey (dashboard/signin.py)."""
    with tx(request) as conn:
        removal.require_present(conn, run_id)
        overrides.accept(conn, run_id, body.task_id, body.attempt, body.reason)
        return ingest.get_run(conn, run_id)


@router.post("/runs/{run_id}/artifacts", response_model=Artifact, status_code=201)
async def upload_artifact(
    run_id: str, request: Request, role: str, filename: str, kind: str = "output",
    caller: str = Depends(require_any), content_type: str | None = Header(None),
    x_task_id: str | None = Header(None), x_node_id: str | None = Header(None),
    x_lease_id: str | None = Header(None),
):
    artifacts.check_names(role, filename, kind)
    if caller == "worker" and x_node_id == routing.CLOUD_NODE:
        raise HTTPException(403, "reserved node_id")
    proof = {"task_id": x_task_id, "node_id": x_node_id, "lease_id": x_lease_id}
    meta = {"run_id": run_id, "role": role, "kind": kind, "filename": filename,
            "content_type": artifacts.clean_content_type(content_type)}
    return await ingest.ingest(request.app.state.db, request.app.state.runs_root,
                               request.stream(), caller, proof, meta)


@router.get("/runs/{run_id}/artifacts/{artifact_id}/download")
def download_artifact(
    run_id: str, artifact_id: str, request: Request, caller: str = Depends(require_any),
    x_task_id: str | None = Header(None), x_node_id: str | None = Header(None),
    x_lease_id: str | None = Header(None),
):
    if caller == "worker" and not (x_task_id and x_node_id and x_lease_id):
        raise HTTPException(403, "workers may only download the work they are reviewing")
    with tx(request) as conn:
        row = db.artifact_row(conn, run_id, artifact_id)
        if row is None:
            raise leases.NotFound("unknown artifact")
        if caller == "worker":
            if x_node_id == routing.CLOUD_NODE:
                raise HTTPException(403, "reserved node_id")
            outcomes.require_review_of(conn, run_id, row["task_id"], x_task_id,
                                       x_node_id, x_lease_id)
    path = artifacts.resolve_inside(request.app.state.runs_root, row["rel_path"])
    if not path.is_file():
        raise leases.NotFound("artifact file is missing")
    # Always an attachment, so uploaded HTML never renders on this origin.
    return FileResponse(path, filename=row["filename"],
                        media_type="application/octet-stream",
                        headers={"X-Content-SHA256": row["sha256"],
                                 "X-Content-Type-Options": "nosniff"})
