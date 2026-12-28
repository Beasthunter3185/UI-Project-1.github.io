"""The voice relay's few routes. Sound goes through the two WebSockets only."""

import asyncio
import json
import re

from fastapi import APIRouter, Request, WebSocket
from pydantic import ValidationError

from ..auth import speaks_for
from ..voice_relay import Hello, Station
from ..voice_talk import Talk
from .common import DASHBOARD

router = APIRouter()
_NODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


async def _first(socket: WebSocket) -> dict:
    """The first message has to come soon: an open connection that says nothing costs memory."""
    try:
        found = json.loads(await asyncio.wait_for(socket.receive_text(), 10))
        return found if isinstance(found, dict) else {}
    except Exception:
        return {}


@router.get("/voice", dependencies=DASHBOARD)
async def voice_state(request: Request) -> dict:
    relay = request.app.state.voice
    return {"mouths": [s.public() for s in relay.parts("mouth")], "ears": [s.public() for s in relay.parts("ears")]}


@router.post("/voice/ticket", dependencies=DASHBOARD)
async def voice_ticket(request: Request) -> dict:
    """Opens /live once, within 30 seconds. /live itself trusts nothing else: it is also reachable directly."""
    return {"ticket": request.app.state.voice.ticket()}


@router.websocket("/voice/link/{node_id}")
async def link(socket: WebSocket, node_id: str):
    """A PC's mouth or ears."""
    scheme, _, token = (socket.headers.get("authorization") or "").partition(" ")

    def known() -> bool:
        with socket.app.state.db.transaction() as conn:
            return speaks_for(conn, socket.app.state.settings, token, node_id)
    if scheme.lower() != "bearer" or not _NODE.fullmatch(node_id) or not await asyncio.to_thread(known):
        await socket.close(1008)  # Before accept: a plain 403.
        return
    await socket.accept()
    try:
        hello = Hello.model_validate(await _first(socket))
    except ValidationError:
        await socket.close(1008)
        return
    await socket.app.state.voice.join(Station(socket, node_id, token, hello))


@router.websocket("/live")
async def live(socket: WebSocket):
    """The device that listens. Its ticket is the first message, so it never stands in an address or a log."""
    await socket.accept()
    relay = socket.app.state.voice
    if not relay.redeem((await _first(socket)).get("ticket")):
        await socket.close(1008)
        return
    await Talk(socket.app, socket, relay).run()
