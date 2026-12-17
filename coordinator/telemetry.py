"""Server-sent events stream over the events table."""

import asyncio
import json

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from .auth import require_dashboard

POLL_SECONDS = 1.0
KEEPALIVE_POLLS = 15  # Idle comment lines stop proxies from closing the stream.

router = APIRouter(dependencies=[Depends(require_dashboard)])


def format_event(row) -> str:
    body = {"ts": row["ts"], **json.loads(row["data"])}
    return f"id: {row['id']}\nevent: {row['type']}\ndata: {json.dumps(body)}\n\n"


async def event_stream(request: Request, last_id: int):
    idle = 0
    while not await request.is_disconnected():
        # SQLite calls block, so they run off the event loop.
        rows = await asyncio.to_thread(request.app.state.db.events_after, last_id)
        for row in rows:
            last_id = row["id"]
            yield format_event(row)
        if rows:
            idle = 0
            continue  # Drain any backlog before sleeping.
        idle += 1
        if idle >= KEEPALIVE_POLLS:
            idle = 0
            yield ": keepalive\n\n"
        await asyncio.sleep(POLL_SECONDS)


@router.get("/events")
async def events(request: Request, last_event_id: str | None = Header(default=None)):
    value = last_event_id or ""
    last_id = int(value) if value.isascii() and value.isdigit() else 0
    return StreamingResponse(
        event_stream(request, last_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
