"""The assistant's questions for permission and its workspaces. Dashboard token only; behind sign-in, every change here
needs a passkey, except saying no and throwing away."""

from fastapi import APIRouter, Request

from .. import assistant, permits, suggestions, workspaces
from ..permits import Answer, Permit
from ..suggestions import Suggestion
from ..workspaces import Kept, Workspace
from .common import DASHBOARD, tx

router = APIRouter(prefix="/assistant", dependencies=DASHBOARD)


@router.get("/permits", response_model=list[Permit])
def open_questions(request: Request):
    with tx(request) as conn:
        return permits.pending(conn)


@router.post("/permits/{permit_id}", response_model=list[Permit])
def answer(permit_id: str, body: Answer, request: Request):
    """Returns the questions that are still open."""
    with tx(request) as conn:
        assistant.answered(conn, permit_id, body.answer)
        return permits.pending(conn)


@router.get("/suggestions", response_model=list[Suggestion])
def suggested(request: Request):
    with tx(request) as conn:
        return suggestions.now(conn, bool(request.app.state.settings.publisher_auth_token))


@router.get("/chats/{chat_id}/workspaces", response_model=list[Workspace])
def of_chat(chat_id: str, request: Request):
    with tx(request) as conn:
        return workspaces.of_chat(conn, chat_id)


@router.get("/workspaces/{workspace_id}/picture")
def picture(workspace_id: str, request: Request):
    """The newest picture of its app, as base64: a page cannot send its token with an <img>."""
    with tx(request) as conn:
        return {"jpeg": workspaces.row(conn, workspace_id)["shot"]}


@router.post("/workspaces/{workspace_id}/keep", response_model=Workspace)
def keep(workspace_id: str, body: Kept, request: Request):
    """Merges the changes into the folder on the PC, if nothing of the operator's is in the way."""
    with tx(request) as conn:
        return workspaces.finish(conn, workspace_id, "keep", body.head_sha)


@router.post("/workspaces/{workspace_id}/drop", response_model=Workspace)
def drop(workspace_id: str, request: Request):
    with tx(request) as conn:
        return workspaces.finish(conn, workspace_id, "drop")
