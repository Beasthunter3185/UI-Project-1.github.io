"""The assistant's chats. Dashboard token only. Nothing here acts: cards call the normal routes, and changes to files
need a permission (workspaces.py)."""

from fastapi import APIRouter, Request, Response

from .. import assistant, assistant_chats
from ..assistant_chats import ChatDetail, ChatList, Say
from .common import DASHBOARD, tx

router = APIRouter(prefix="/assistant/chats", dependencies=DASHBOARD)


@router.get("", response_model=ChatList)
def list_chats(request: Request):
    with tx(request) as conn:
        return assistant_chats.list_all(conn)


@router.post("", response_model=ChatDetail, status_code=201)
def start_chat(body: Say, request: Request):
    with tx(request) as conn:
        assistant.require_model(conn)
        return assistant_chats.detail(conn, assistant_chats.say(conn, None, body.content, body.spoken))


@router.get("/{chat_id}", response_model=ChatDetail)
def read_chat(chat_id: str, request: Request):
    with tx(request) as conn:
        return assistant_chats.detail(conn, chat_id)


@router.post("/{chat_id}/messages", response_model=ChatDetail, status_code=201)
def say(chat_id: str, body: Say, request: Request):
    with tx(request) as conn:
        assistant.require_model(conn)
        return assistant_chats.detail(conn, assistant_chats.say(conn, chat_id, body.content, body.spoken))


@router.post("/{chat_id}/stop", response_model=ChatDetail)
def stop(chat_id: str, request: Request):
    with tx(request) as conn:
        assistant.halt(conn, chat_id)
        return assistant_chats.detail(conn, chat_id)


@router.post("/{chat_id}/cards/{message_id}/pressed", status_code=204)
def pressed(chat_id: str, message_id: int, request: Request):
    with tx(request) as conn:
        assistant_chats.press(conn, chat_id, message_id)
    return Response(status_code=204)


@router.delete("/{chat_id}", status_code=204)
def remove_chat(chat_id: str, request: Request):
    """Deletes the chat for good."""
    with tx(request) as conn:
        assistant.halt(conn, chat_id)
        assistant_chats.remove(conn, chat_id)
    return Response(status_code=204)
