"""The repos of a schematic and their file names. Dashboard token only."""

from fastapi import APIRouter, Request

from .. import repo_listing, schematics, sources
from ..schematic_models import SessionDetail, SourceAdd, SourceUpdate
from .common import DASHBOARD, tx

router = APIRouter(prefix="/schematics/{session_id}/sources", dependencies=DASHBOARD)


@router.post("", response_model=SessionDetail, status_code=201)
def add(session_id: str, body: SourceAdd, request: Request):
    with tx(request) as conn:
        schematics._require(conn, session_id, "open")
        sources.add(conn, session_id, **body.model_dump())
        return schematics.detail(conn, session_id)


@router.patch("/{repo_id}", response_model=SessionDetail)
def set_base(session_id: str, repo_id: str, body: SourceUpdate, request: Request):
    with tx(request) as conn:
        schematics._require(conn, session_id, "open")
        sources.set_base(conn, session_id, repo_id, body.base_ref)
        return schematics.detail(conn, session_id)


@router.post("/{repo_id}/listing", response_model=repo_listing.Listing, status_code=202)
def list_files(session_id: str, repo_id: str, request: Request):
    """Ask a PC that has the repo for its file names. Poll the session for the result."""
    with tx(request) as conn:
        schematics._require(conn, session_id, "open")
        source = sources.one(conn, session_id, repo_id)
        return repo_listing.request(conn, repo_id, repo_listing.ref_of(source))
