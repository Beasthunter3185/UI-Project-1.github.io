"""Task creation, claiming and stage updates."""

from fastapi import APIRouter, Request

from .. import assistant, desk, handoff_notes, hierarchy, leases, outcomes, removal, repo_listing, repo_looks, repos, runtime_keys, \
    schematic_local
from ..models import (AdvanceRequest, ClaimRequest, ClaimResponse, DeskReport, FailRequest, ListingReport, LookReport,
                      ReplyRequest, Task,
                      TaskCreate, UploadLease, UploadLeaseRequest, Verdict, VerdictRequest)
from .common import ANY_ROLE, DASHBOARD, WORKER, tx

router = APIRouter()


@router.post("/tasks", response_model=Task, status_code=201, dependencies=DASHBOARD)
def create_task(body: TaskCreate, request: Request):
    with tx(request) as conn:
        removal.require_present(conn, body.run_id)
        return leases.create_task(conn, **body.model_dump(),
                                  master_key=request.app.state.settings.master_key)


@router.post("/tasks/claim", response_model=ClaimResponse, dependencies=WORKER)
def claim(body: ClaimRequest, request: Request):
    with tx(request) as conn:
        task, lease = leases.claim(conn, body.node_id, body.repos, body.without_model)
        source = outcomes.review_input(conn, task) if task else None
        repo = repos.assignment(conn, task)
        reply, listing = schematic_local.is_reply(conn, task) or assistant.is_reply(conn, task), repo_listing.job(conn, task)
        wanted, look = repo_looks.job(conn, task), desk.job(conn, task)
        request.app.state.repo_folders[body.node_id] = body.repos
        if not reply:
            task = handoff_notes.prepare(conn, request.app.state.runs_root, task)
    return ClaimResponse(task=task, lease=lease, review_input=source, repo=repo,
                         schematic_reply=reply, listing=listing, look=wanted, desk=look)


@router.get("/tasks/{task_id}", response_model=Task, dependencies=ANY_ROLE)
def read_task(task_id: str, request: Request):
    with tx(request) as conn:
        leases.expire_stale(conn)
        return leases.get_task(conn, task_id)


@router.post("/tasks/{task_id}/advance", response_model=Task, dependencies=WORKER)
def advance(task_id: str, body: AdvanceRequest, request: Request):
    with tx(request) as conn:
        return leases.advance(conn, task_id, body.node_id, body.lease_id, body.to_stage)


@router.post("/tasks/{task_id}/verdict", response_model=Task, dependencies=WORKER)
def verdict(task_id: str, body: VerdictRequest, request: Request):
    with tx(request) as conn:
        return outcomes.record_verdict(conn, task_id, **body.model_dump())


@router.post("/tasks/{task_id}/fail", response_model=Task, dependencies=WORKER)
def fail(task_id: str, body: FailRequest, request: Request):
    """The model could not be run (for example it is not installed), so no answer was judged."""
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
        task, reason = leases.get_task(conn, task_id), runtime_keys.snippet(body.reason)
        if schematic_local.failed(conn, task, reason) or assistant.failed(conn, task, reason) \
                or repo_listing.failed(conn, task, reason) or repo_looks.failed(conn, task, reason) or hierarchy.step(conn, task, reason):
            return leases.get_task(conn, task_id)
        return outcomes.record_verdict(conn, task_id, verdict=Verdict.FAIL,
                                       **body.model_dump())


@router.post("/tasks/{task_id}/reply", response_model=Task, dependencies=WORKER)
def reply(task_id: str, body: ReplyRequest, request: Request):
    """The answer to a schematic or the assistant. Ends the task; it only adds text, a draft or a card."""
    with tx(request) as conn:
        if assistant.is_reply(conn, leases.get_task(conn, task_id)):
            return assistant.reply(conn, request.app, task_id, **body.model_dump())
        return schematic_local.reply(conn, task_id, **body.model_dump())


@router.post("/tasks/{task_id}/listing", response_model=Task, dependencies=WORKER)
def listing(task_id: str, body: ListingReport, request: Request):
    """The file names of a repo. Ends the task."""
    with tx(request) as conn:
        return repo_listing.finish(conn, task_id, **body.model_dump())


@router.post("/tasks/{task_id}/look", response_model=Task, dependencies=WORKER)
def look(task_id: str, body: LookReport, request: Request):
    """What a planning model asked to see. Ends the task; the plan's message goes on."""
    with tx(request) as conn:
        return repo_looks.finish(conn, task_id, **body.model_dump())


@router.post("/tasks/{task_id}/desk", response_model=Task, dependencies=WORKER)
def desk_done(task_id: str, body: DeskReport, request: Request):
    """What the assistant asked a PC to do. Ends the task; the answer goes on."""
    with tx(request) as conn:
        return assistant.looked(conn, task_id, body.node_id, body.lease_id, body.results, body.state)


@router.post("/tasks/{task_id}/upload-lease", response_model=UploadLease, dependencies=WORKER)
def upload_lease(task_id: str, body: UploadLeaseRequest, request: Request):
    with tx(request) as conn:
        return outcomes.upload_lease(conn, task_id, body.node_id, body.sha256)
