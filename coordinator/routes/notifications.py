"""Persisted notifications for action items. Dashboard token only."""

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from .. import app_config, leases, notifications
from .common import DASHBOARD, tx

router = APIRouter(prefix="/notifications", dependencies=DASHBOARD)


class Empty(BaseModel):
    """Like unblock, these POSTs need a JSON body even when it is empty: send {}."""
    model_config = ConfigDict(extra="forbid")


@router.get("")
def list_notifications(request: Request, unread: bool = False,
                       limit: int = Query(100, ge=1, le=500)):
    with tx(request) as conn:
        return {"unread": notifications.unread_count(conn),
                "items": notifications.list_items(conn, unread, limit)}


@router.get("/short")
def short_list(request: Request, more: int = Query(0, ge=0, le=500)):
    """One line per action item: all unread ones, and read ones within the display limits."""
    with tx(request) as conn:
        limits = app_config.load(conn).display
        return notifications.short(conn, limits.note_days, limits.note_count, more)


@router.post("/read-all")
def read_all(body: Empty, request: Request):
    with tx(request) as conn:
        return {"marked": notifications.mark_all_read(conn)}


@router.post("/{notification_id}/read", status_code=204)
def read_one(notification_id: int, request: Request):
    with tx(request) as conn:
        if not notifications.mark_read(conn, notification_id):
            raise leases.NotFound("unknown notification")
    return Response(status_code=204)
