"""Role-based bearer authentication: one token each for workers, the dashboard and the publisher."""

import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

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


def require_worker(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(worker_bearer),
) -> None:
    _authorize(request, credentials, "worker")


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


def require_any(
    request: Request,
    # Both read the same header; declaring both lists either token in OpenAPI.
    worker: HTTPAuthorizationCredentials | None = Depends(worker_bearer),
    dashboard: HTTPAuthorizationCredentials | None = Depends(dashboard_bearer),
) -> str:
    """Return which role authenticated, for routes whose rules differ by role."""
    return _authorize(request, worker or dashboard, "worker", "dashboard")
