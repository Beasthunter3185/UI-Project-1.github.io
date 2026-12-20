"""Runs and their artifacts.

Uploads send the file as the raw request body (no multipart dependency). A worker
must also prove a live lease with X-Task-Id, X-Node-Id and X-Lease-Id.
"""

import asyncio
import json
import os
import shutil
import time
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse

from .. import artifacts, db, leases, outcomes
from ..auth import require_any
from ..models import Artifact, Run, RunCreate, RunDetail, UnblockRequest
from .common import DASHBOARD, tx

router = APIRouter()


def _run(row) -> Run:
    return Run(**{**dict(row), "spec": json.loads(row["spec"])})


def _get_run(conn, run_id: str) -> Run:
    row = db.run_row(conn, run_id)
    if row is None:
        raise leases.NotFound("unknown run")
    return _run(row)


@router.post("/runs", response_model=Run, status_code=201, dependencies=DASHBOARD)
def create_run(body: RunCreate, request: Request):
    run_id, now = uuid.uuid4().hex[:12], time.time()
    slug, relative = artifacts.run_relative_path(body.topic, run_id, now)
    run = Run(run_id=run_id, topic_slug=slug, run_dir=relative,
              created_at=now, updated_at=now, **body.model_dump())
    root = request.app.state.runs_root
    artifacts.create_run_dir(root, relative, run.model_dump(mode="json"))
    try:
        with tx(request) as conn:
            db.insert_run(conn, run.model_dump(mode="json", exclude={"slug", "path", "work_branch"}))
            db.add_event(conn, "run.created", run_id=run_id, topic=body.topic)
    except BaseException:
        # No index row, so do not leave an orphan directory behind.
        shutil.rmtree(artifacts.resolve_inside(root, relative), ignore_errors=True)
        raise
    return run


@router.get("/runs", response_model=list[Run], dependencies=DASHBOARD)
def list_runs(request: Request, limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0)):
    with tx(request) as conn:
        return [_run(row) for row in db.run_rows(conn, limit, offset)]


@router.get("/runs/{run_id}", response_model=RunDetail, dependencies=DASHBOARD)
def read_run(run_id: str, request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        return RunDetail(
            **_get_run(conn, run_id).model_dump(),
            tasks=[leases.to_task(row) for row in db.task_rows_for_run(conn, run_id)],
            artifacts=[Artifact(**dict(r)) for r in db.artifact_rows_for_run(conn, run_id)])


@router.post("/runs/{run_id}/unblock", response_model=Run, dependencies=DASHBOARD)
def unblock_run(run_id: str, body: UnblockRequest, request: Request):
    with tx(request) as conn:
        outcomes.unblock(conn, run_id, body.note, body.add_retries)
        return _get_run(conn, run_id)


def _check_upload(conn, run_id: str, role: str, caller: str, proof: dict) -> Run:
    """Run before reading the body, and again in the transaction that publishes."""
    run = _get_run(conn, run_id)
    if caller == "worker":
        if not all(proof.values()):
            raise HTTPException(422, "worker uploads need X-Task-Id, X-Node-Id, X-Lease-Id")
        leases.require_lease(conn, **proof)
    if proof["task_id"]:
        task = leases.get_task(conn, proof["task_id"])
        if task.run_id != run_id:
            raise leases.LeaseError("task does not belong to this run")
        if task.role and task.role != role:
            raise leases.LeaseError(f"task is restricted to role {task.role}")
    return run


def _precheck(request: Request, run_id: str, role: str, caller: str, proof: dict) -> Run:
    with tx(request) as conn:
        return _check_upload(conn, run_id, role, caller, proof)


def _publish(request: Request, temp, caller: str, proof: dict, meta: dict) -> Artifact:
    run_id, role, kind = meta["run_id"], meta["role"], meta["kind"]
    with tx(request) as conn:
        # The lease may have expired or compute been switched OFF during the upload.
        run = _check_upload(conn, run_id, role, caller, proof)
        task_id, filename = proof["task_id"], meta["filename"]
        old = db.find_artifact(conn, run_id, task_id, kind, filename)
        if old and old["role"] != role:
            raise leases.LeaseError(f"already stored under role {old['role']}")
        rel_path = old["rel_path"] if old else artifacts.artifact_path(
            run.run_dir, role, task_id, kind, filename)
        if not old and db.artifact_at(conn, rel_path):
            raise leases.LeaseError("another artifact already uses this path")
        now = time.time()
        artifact = Artifact(**{
            **meta, "filename": old["filename"] if old else filename},
            artifact_id=old["artifact_id"] if old else uuid.uuid4().hex,
            task_id=task_id, node_id=proof["node_id"] if caller == "worker" else None,
            rel_path=rel_path, created_at=now)
        db.save_artifact(conn, artifact.model_dump(exclude={"path"}))
        db.touch_run(conn, run_id, now)
        db.add_event(conn, "artifact.stored", run_id=run_id, role=role, kind=kind,
                     artifact_id=artifact.artifact_id, sha256=artifact.sha256)
        # Last step before COMMIT: a failed rename rolls the metadata back.
        target = artifacts.resolve_inside(request.app.state.runs_root, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(temp, target)
        except PermissionError as exc:  # Windows: the old file is being downloaded.
            raise leases.LeaseError("artifact is in use, retry") from exc
    return artifact


@router.post("/runs/{run_id}/artifacts", response_model=Artifact, status_code=201)
async def upload_artifact(
    run_id: str, request: Request, role: str, filename: str, kind: str = "output",
    caller: str = Depends(require_any), content_type: str | None = Header(None),
    x_task_id: str | None = Header(None), x_node_id: str | None = Header(None),
    x_lease_id: str | None = Header(None),
):
    artifacts.check_names(role, filename, kind)
    proof = {"task_id": x_task_id, "node_id": x_node_id, "lease_id": x_lease_id}
    # SQLite calls block, so they run off the event loop.
    run = await asyncio.to_thread(_precheck, request, run_id, role, caller, proof)
    rel_path = artifacts.artifact_path(run.run_dir, role, x_task_id, kind, filename)
    directory = artifacts.resolve_inside(request.app.state.runs_root, rel_path).parent
    temp, size, sha256 = await artifacts.stage_upload(
        directory, request.stream(), artifacts.MAX_ARTIFACT_BYTES)
    meta = {"run_id": run_id, "role": role, "kind": kind, "filename": filename,
            "content_type": artifacts.clean_content_type(content_type),
            "size_bytes": size, "sha256": sha256}
    try:
        return await asyncio.to_thread(_publish, request, temp, caller, proof, meta)
    finally:
        temp.unlink(missing_ok=True)  # Already gone if it was published.


@router.get("/runs/{run_id}/artifacts/{artifact_id}/download", dependencies=DASHBOARD)
def download_artifact(run_id: str, artifact_id: str, request: Request):
    with tx(request) as conn:
        row = db.artifact_row(conn, run_id, artifact_id)
    if row is None:
        raise leases.NotFound("unknown artifact")
    path = artifacts.resolve_inside(request.app.state.runs_root, row["rel_path"])
    if not path.is_file():
        raise leases.NotFound("artifact file is missing")
    # Always an attachment, so uploaded HTML never renders on this origin.
    return FileResponse(path, filename=row["filename"],
                        media_type="application/octet-stream",
                        headers={"X-Content-SHA256": row["sha256"],
                                 "X-Content-Type-Options": "nosniff"})
