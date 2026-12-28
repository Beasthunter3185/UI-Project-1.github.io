"""Role-based bearer authentication: one token each for workers, the dashboard and the publisher.

A paired PC has its own worker token (enroll.py). That token speaks for that PC only, and a
paired or shut-out PC can no longer be spoken for with the shared one."""

import asyncio
import re

import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import enroll

_ARTIFACTS = re.compile(r"/runs/[^/]+/artifacts(/[^/]+/download)?")
# Separate scheme names so /docs shows which token each route needs.
worker_bearer = HTTPBearer(scheme_name="WorkerToken", auto_error=False)
dashboard_bearer = HTTPBearer(scheme_name="DashboardToken", auto_error=False)
publisher_bearer = HTTPBearer(scheme_name="PublisherToken", auto_error=False)


def _matches(token: str, expected: str) -> bool:
    # Constant-time comparison; bytes so non-ASCII input is rejected, not a crash.
    return secrets.compare_digest(token.encode(), expected.encode())


def _authorize(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    *allowed: str,
) -> str:
    settings = request.app.state.settings
    tokens = {"worker": settings.worker_auth_token,
              "dashboard": settings.dashboard_auth_token,
              "publisher": settings.publisher_auth_token}
    role = None
    if credentials is not None:
        for name, expected in tokens.items():
            if expected and _matches(credentials.credentials, expected):
                role = name
    if role is None:
        raise HTTPException(401, "invalid or missing token",
                            headers={"WWW-Authenticate": "Bearer"})
    if role not in allowed:
        raise HTTPException(403, "token not permitted for this endpoint")
    return role


async def _claimed_node(request: Request) -> str | None:
    """The node this request says it comes from, read from where the route itself reads it."""
    if "node_id" in request.path_params:
        return request.path_params["node_id"]
    if _ARTIFACTS.fullmatch(request.url.path):  # The body is the file, so the headers count.
        return request.headers.get("X-Node-Id")
    try:
        body = await request.json()  # Cached: the route reads the same bytes.
    except ValueError:
        return None
    return body.get("node_id") if isinstance(body, dict) else None


def _tokens(request: Request, token: str, node_id: str | None) -> tuple[str | None, str | None]:
    """(the node this token belongs to, how the named node must sign in)"""
    with request.app.state.db.transaction() as conn:
        return enroll.node_of(conn, token), enroll.access(conn).get(node_id)


async def _worker(request: Request, credentials: HTTPAuthorizationCredentials | None) -> bool:
    """True for a worker's token. Refuses one that speaks for another PC."""
    if credentials is None:
        return False
    settings = request.app.state.settings
    shared = bool(settings.worker_auth_token) and _matches(credentials.credentials, settings.worker_auth_token)
    if not shared and any(_matches(credentials.credentials, t) for t in (
            settings.dashboard_auth_token, settings.publisher_auth_token) if t):
        return False
    node_id = await _claimed_node(request)
    owner, access = await asyncio.to_thread(_tokens, request, credentials.credentials, node_id)
    if not shared and owner is None:
        return False
    reading = request.method == "GET" and node_id is None
    if not reading and (access is not None if shared else owner != node_id):
        raise HTTPException(403, "this token may not act for that node")
    return True


async def require_worker(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(worker_bearer),
) -> None:
    if not await _worker(request, credentials):
        _authorize(request, credentials, "worker")


def speaks_for(conn, settings, token: str, node_id: str) -> bool:
    """For a PC's open connection (routes/voice.py): may this token act for this node now?"""
    if settings.worker_auth_token and _matches(token, settings.worker_auth_token):
        return node_id not in enroll.access(conn)
    return bool(token) and enroll.node_of(conn, token) == node_id


def require_dashboard(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(dashboard_bearer),
) -> None:
    _authorize(request, credentials, "dashboard")


def require_publisher(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(publisher_bearer),
) -> None:
    _authorize(request, credentials, "publisher")


async def require_any(
    request: Request,
    # Both read the same header; declaring both lists either token in OpenAPI.
    worker: HTTPAuthorizationCredentials | None = Depends(worker_bearer),
    dashboard: HTTPAuthorizationCredentials | None = Depends(dashboard_bearer),
) -> str:
    """Return which role authenticated, for routes whose rules differ by role."""
    if await _worker(request, worker or dashboard):
        return "worker"
    return _authorize(request, worker or dashboard, "dashboard")
