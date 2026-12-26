"""Schematic sessions. Dashboard token only."""

from fastapi import APIRouter, Query, Request

from .. import handoff, plan_library, run_create, schematic_planner, schematics, sources
from ..errors import NotFound
from ..schematic_models import (DraftSave, DraftVersion, Freeze, Frozen, Generate, HandedOff,
                                HandOff, Message, MessageCreate, Rename, Session, SessionCreate,
                                SessionDetail, VersionLine)
from .common import DASHBOARD, tx

router = APIRouter(prefix="/schematics", dependencies=DASHBOARD)


@router.post("", response_model=Session, status_code=201)
def create(body: SessionCreate, request: Request):
    with tx(request) as conn:
        return schematics.create(conn, body)


@router.get("", response_model=list[Session])
def list_sessions(request: Request, limit: int = Query(50, ge=1, le=200), archived: bool | None = None):
    """archived: only those, or only the others. Without it, all."""
    with tx(request) as conn:
        return schematics.list_all(conn, limit, archived)


@router.get("/{session_id}", response_model=SessionDetail)
def read(session_id: str, request: Request):
    with tx(request) as conn:
        return schematics.detail(conn, session_id)


@router.post("/{session_id}/messages", response_model=Message, status_code=201)
def add_message(session_id: str, body: MessageCreate, request: Request):
    """Stores a turn. Nothing is sent to a model until /generate."""
    with tx(request) as conn:
        return schematics.add_message(conn, session_id, body.content)


@router.post("/{session_id}/generate", response_model=Message, status_code=202)
def generate(session_id: str, body: Generate, request: Request):
    """Queues one reply. Poll the session: the message goes from pending to done or failed."""
    with tx(request) as conn:
        return schematic_planner.request(conn, session_id, body.mode)


@router.put("/{session_id}/draft", response_model=DraftVersion)
def save_draft(session_id: str, body: DraftSave, request: Request):
    with tx(request) as conn:
        return schematics.save_draft(conn, session_id, body.base_version, body.draft, "operator")


@router.get("/{session_id}/drafts", response_model=list[VersionLine])
def list_versions(session_id: str, request: Request):
    with tx(request) as conn:
        return plan_library.versions(conn, session_id)


@router.get("/{session_id}/drafts/{version}", response_model=DraftVersion)
def read_draft(session_id: str, version: int, request: Request):
    """An earlier version, for example to go back to it by saving it again."""
    with tx(request) as conn:
        found = schematics.draft(conn, session_id, version)
    if found is None:
        raise NotFound("unknown draft version")
    return found


@router.post("/{session_id}/freeze", response_model=Frozen)
def freeze(session_id: str, body: Freeze, request: Request):
    with tx(request) as conn:
        return schematics.freeze(conn, session_id, body.version, body.accept_open_questions)


@router.post("/{session_id}/reopen", response_model=Session)
def reopen(session_id: str, request: Request):
    with tx(request) as conn:
        return schematics.reopen(conn, session_id)


@router.post("/{session_id}/archive", response_model=Session)
def archive(session_id: str, request: Request):
    with tx(request) as conn:
        return plan_library.archive(conn, session_id)


@router.post("/{session_id}/restore", response_model=Session)
def restore(session_id: str, request: Request):
    with tx(request) as conn:
        return plan_library.restore(conn, session_id)


@router.patch("/{session_id}", response_model=Session)
def rename(session_id: str, body: Rename, request: Request):
    with tx(request) as conn:
        return plan_library.rename(conn, session_id, body.title)


@router.post("/{session_id}/copy", response_model=Session, status_code=201)
def copy(session_id: str, request: Request):
    """A new plan with the newest version and the repos, without the chat and the cloud permission."""
    with tx(request) as conn:
        return plan_library.copy(conn, session_id)


@router.post("/{session_id}/hand-off", response_model=HandedOff, status_code=201)
def hand_off(session_id: str, body: HandOff, request: Request):
    """Creates one run per repo, each holding its part of the plan. No task exists until it is approved in Alerts."""
    state = request.app.state
    with tx(request) as conn:
        wanted = handoff.requests(conn, session_id, body)
    for repo_id, run_body in wanted:
        run_create.create(state, run_body, after=lambda conn, run, repo_id=repo_id: handoff.attach(
            conn, session_id, repo_id, run, state.settings.master_key))
    with tx(request) as conn:
        return HandedOff(**schematics.get(conn, session_id).model_dump(),
                         sources=sources.describe(conn, session_id),
                         loop_schema_status="pending")
