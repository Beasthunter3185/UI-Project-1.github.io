"""Server-sent events.

/events replays the raw event log. /events/stream pushes live state changes.
"""

import asyncio
import json

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from .auth import require_dashboard

try:  # FastAPI 0.135+: encodes events and sends keep-alive pings itself.
    from fastapi.sse import EventSourceResponse, ServerSentEvent
except ImportError:
    EventSourceResponse = ServerSentEvent = None

POLL_SECONDS = 1.0
KEEPALIVE_POLLS = 15  # Idle comment lines stop proxies from closing the stream.
PING_SECONDS = 15
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

router = APIRouter(dependencies=[Depends(require_dashboard)])


async def subscription(request: Request):
    queue = await request.app.state.broker.subscribe()
    try:
        yield queue
    finally:  # Runs once the response ends, including on client disconnect.
        request.app.state.broker.unsubscribe(queue)


if EventSourceResponse is not None:
    @router.get("/events/stream", response_class=EventSourceResponse)
    async def stream(queue: asyncio.Queue = Depends(subscription)):
        yield ServerSentEvent(comment="connected")
        while (message := await queue.get()) is not None:
            yield ServerSentEvent(event=message[0], data=message[1])
else:
    async def _plain_stream(broker, queue: asyncio.Queue):
        try:
            yield ": connected\n\n"
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), PING_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if message is None:
                    return
                yield f"event: {message[0]}\ndata: {json.dumps(message[1])}\n\n"
        finally:
            broker.unsubscribe(queue)

    @router.get("/events/stream")
    async def stream(request: Request):
        # Older FastAPI closes yield dependencies before streaming, so subscribe here.
        broker = request.app.state.broker
        return StreamingResponse(_plain_stream(broker, await broker.subscribe()),
                                 media_type="text/event-stream", headers=_SSE_HEADERS)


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
    return StreamingResponse(event_stream(request, last_id),
                             media_type="text/event-stream", headers=_SSE_HEADERS)
