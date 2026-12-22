"""Runs and their artifacts.

Uploads send the file as the raw request body (no multipart dependency). A worker
must also prove a live lease with X-Task-Id, X-Node-Id and X-Lease-Id.
"""

import shutil
import time
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse

from .. import artifacts, chain, db, ingest, leases, outcomes, repos, routing
from ..auth import require_any
from ..models import Artifact, Run, RunCreate, RunDetail, UnblockRequest
from .common import DASHBOARD, tx

router = APIRouter()


@router.post("/runs", response_model=Run, status_code=201, dependencies=DASHBOARD)
def create_run(body: RunCreate, request: Request):
    run_id, now = uuid.uuid4().hex[:12], time.time()
    slug, relative = artifacts.run_relative_path(body.topic, run_id, now)
    with tx(request) as conn:
        route = routing.resolve(conn, body.provider_id, body.preferred_backend,
                                check_role=False)
        repos.check_run(conn, body, route)
        chain.validate_routes(conn, body.role_routing, request.app.state.settings.master_key)
    if route["provider_id"]:
        route["model"] = None  # Each task takes its provider's model.
    spec = body.spec
    if body.auto_fan_out and body.chain_reviews:
        # Read back by chain.on_done; never sent to workers (the task payload omits it).
        spec = {**spec, "orchestration": {"chain_reviews": True, "role_routing": {
            role: r.model_dump(exclude_none=True) for role, r in body.role_routing.items()}}}
    run = Run(run_id=run_id, topic_slug=slug, run_dir=relative, created_at=now,
              updated_at=now, **route, spec=spec,
              **body.model_dump(exclude={"provider_id", "preferred_backend", "auto_fan_out",
                                         "chain_reviews", "role_routing", "spec"}))
    root = request.app.state.runs_root
    artifacts.create_run_dir(root, relative, run.model_dump(mode="json"))
    try:
        with tx(request) as conn:
            db.insert_run(conn, run.model_dump(mode="json", exclude={"slug", "path", "work_branch"}))
            db.add_event(conn, "run.created", run_id=run_id, topic=body.topic)
            if body.auto_fan_out:
                # Same transaction: if routing rejects the role, the run row rolls
                # back and the directory is removed below. create_task syncs the run.
                seed = chain.developer_route(body, route)
                payload = {"prompt": body.topic, **body.spec}
                if seed.pop("model"):
                    payload["model"] = body.role_routing["developer"].model
                leases.create_task(
                    conn, body.topic, payload, run_id=run_id, role="developer", **seed,
                    master_key=request.app.state.settings.master_key)
    except BaseException:
        # No index row, so do not leave an orphan directory behind.
        shutil.rmtree(artifacts.resolve_inside(root, relative), ignore_errors=True)
        raise
    return run


@router.get("/runs", response_model=list[Run], dependencies=DASHBOARD)
def list_runs(request: Request, limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0)):
    with tx(request) as conn:
        return [Run.from_row(row) for row in db.run_rows(conn, limit, offset)]


@router.get("/runs/{run_id}", response_model=RunDetail, dependencies=DASHBOARD)
def read_run(run_id: str, request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        return RunDetail(
            **ingest.get_run(conn, run_id).model_dump(),
            tasks=[leases.to_task(row) for row in db.task_rows_for_run(conn, run_id)],
            artifacts=[Artifact(**dict(r)) for r in db.artifact_rows_for_run(conn, run_id)])


@router.post("/runs/{run_id}/unblock", response_model=Run, dependencies=DASHBOARD)
def unblock_run(run_id: str, body: UnblockRequest, request: Request):
    with tx(request) as conn:
        outcomes.unblock(conn, run_id, body.note, body.add_retries)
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
