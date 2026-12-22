"""Read-only view of the shared pools and per-provider request limits."""

from fastapi import APIRouter, Request

from .. import limits
from .common import DASHBOARD, tx

router = APIRouter()


@router.get("/limits", dependencies=DASHBOARD)
def read_limits(request: Request):
    """Pool slots in use and each provider's rpm window and cooldown. No keys, no bodies."""
    with tx(request) as conn:
        return {"pools": limits.pool_usage(conn),
                "providers": request.app.state.limits.snapshot(conn)}
