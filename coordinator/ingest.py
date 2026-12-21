"""Publishes an artifact: lease checks, temp file, SHA-256, atomic rename, index row."""

import asyncio
import os
import shutil
import time
import uuid

from fastapi import HTTPException

from . import artifacts, db, leases
from .models import Artifact, Run


def get_run(conn, run_id: str) -> Run:
    row = db.run_row(conn, run_id)
    if row is None:
        raise leases.NotFound("unknown run")
    return Run.from_row(row)


def _check(conn, run_id: str, role: str, caller: str, proof: dict) -> Run:
    """Run before reading the body, and again in the transaction that publishes."""
    run = get_run(conn, run_id)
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


def _archive_previous(conn, root, old, new_sha: str, run_dir: str, now: float) -> None:
    """Keep what a re-upload overwrites, as kind "history", so a rework can be compared.

    Best effort: failing to keep the old copy must never block the new upload.
    """
    if old["kind"] != "output" or old["sha256"] == new_sha or not old["task_id"]:
        return
    count = conn.execute(
        "SELECT COUNT(*) FROM artifacts WHERE run_id = ? AND task_id = ? AND kind = 'history' "
        "AND filename LIKE ? ESCAPE '\\'",
        (old["run_id"], old["task_id"], old["filename"].replace("_", "\\_") + ".v%")).fetchone()[0]
    name = f"{old['filename']}.v{count + 1}"
    rel = artifacts.artifact_path(run_dir, old["role"], old["task_id"], "history", name)
    try:
        source, copy = artifacts.resolve_inside(root, old["rel_path"]), artifacts.resolve_inside(root, rel)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy)
    except (OSError, artifacts.UnsafePath):
        return
    # Keeps the old upload time and node, which the timeline uses for latency.
    db.save_artifact(conn, {**{k: old[k] for k in (
        "run_id", "task_id", "node_id", "role", "content_type", "size_bytes", "sha256",
        "created_at")}, "artifact_id": uuid.uuid4().hex, "kind": "history",
        "filename": name, "rel_path": rel})


def _precheck(database, run_id: str, role: str, caller: str, proof: dict) -> Run:
    with database.transaction() as conn:
        return _check(conn, run_id, role, caller, proof)


def _publish(database, root, temp, caller: str, proof: dict, meta: dict) -> Artifact:
    run_id, role, kind = meta["run_id"], meta["role"], meta["kind"]
    with database.transaction() as conn:
        # The lease may have expired or compute been switched OFF during the upload.
        run = _check(conn, run_id, role, caller, proof)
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
        target = artifacts.resolve_inside(root, rel_path)
        if old:
            _archive_previous(conn, root, old, meta["sha256"], run.run_dir, now)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(temp, target)
        except PermissionError as exc:  # Windows: the old file is being downloaded.
            raise leases.LeaseError("artifact is in use, retry") from exc
    return artifact


async def ingest(database, root, chunks, caller: str, proof: dict, meta: dict) -> Artifact:
    """meta needs run_id, role, kind, filename and content_type."""
    run_id, role = meta["run_id"], meta["role"]
    # SQLite calls block, so they run off the event loop.
    run = await asyncio.to_thread(_precheck, database, run_id, role, caller, proof)
    rel_path = artifacts.artifact_path(
        run.run_dir, role, proof["task_id"], meta["kind"], meta["filename"])
    directory = artifacts.resolve_inside(root, rel_path).parent
    temp, size, digest = await artifacts.stage_upload(
        directory, chunks, artifacts.MAX_ARTIFACT_BYTES)
    try:
        return await asyncio.to_thread(_publish, database, root, temp, caller, proof,
                                       {**meta, "size_bytes": size, "sha256": digest})
    finally:
        temp.unlink(missing_ok=True)  # Already gone if it was published.
