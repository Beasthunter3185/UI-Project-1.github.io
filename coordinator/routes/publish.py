"""Publishing to GitHub: the operator asks (dashboard token), the publisher program answers
(its own token, PUBLISHER_AUTH_TOKEN, which opens nothing else)."""

import time

from fastapi import APIRouter, Depends, Request, Response

from .. import publish
from ..auth import require_publisher
from ..publish_models import (CheckRequest, Job, PublisherClaim, PublisherReply, PublisherResult,
                              PublishRequest, PublishView)
from .common import DASHBOARD, tx

router = APIRouter()
PUBLISHER = [Depends(require_publisher)]


@router.get("/publish", response_model=PublishView, dependencies=DASHBOARD)
def overview(request: Request):
    seen = getattr(request.app.state, "publisher_seen", None)  # In memory: a hint, not a state.
    online = seen is not None and time.time() - seen < publish.ONLINE_SECONDS
    folders = getattr(request.app.state, "publisher_folders", None) if online else None
    with tx(request) as conn:
        publish.expire(conn)
        return PublishView(
            configured=bool(request.app.state.settings.publisher_auth_token), last_seen=seen,
            online=online, folders=folders, ready=publish.ready(conn),
            jobs=publish.explain(conn, publish.jobs(conn), folders))


@router.post("/publish/check", response_model=Job, status_code=201, dependencies=DASHBOARD)
def check_connection(body: CheckRequest, request: Request):
    with tx(request) as conn:
        return publish.request_check(conn, body.repo_id)


@router.post("/publish", response_model=Job, status_code=201, dependencies=DASHBOARD)
def publish_part(body: PublishRequest, request: Request):
    with tx(request) as conn:
        return publish.request_publish(conn, body.task_id, body.open_pr)


@router.post("/publish/jobs/{job_id}/cancel", status_code=204, dependencies=DASHBOARD)
def cancel(job_id: str, request: Request):
    with tx(request) as conn:
        publish.cancel(conn, job_id)
    return Response(status_code=204)


@router.post("/publish/clear", status_code=204, dependencies=DASHBOARD)
def clear(request: Request):
    with tx(request) as conn:
        publish.expire(conn)
        publish.clear(conn)
    return Response(status_code=204)


@router.post("/publisher/claim", response_model=PublisherReply, dependencies=PUBLISHER)
def claim(body: PublisherClaim, request: Request):
    request.app.state.publisher_seen, request.app.state.publisher_folders = time.time(), body.folders
    with tx(request) as conn:
        return PublisherReply(job=publish.claim(conn, body.folders))


@router.post("/publisher/jobs/{job_id}/result", status_code=204, dependencies=PUBLISHER)
def result(job_id: str, body: PublisherResult, request: Request):
    with tx(request) as conn:
        publish.finish(conn, job_id, body)
    return Response(status_code=204)
