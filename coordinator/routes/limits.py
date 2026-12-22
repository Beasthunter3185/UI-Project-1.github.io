"""Read-only view of the shared pools and per-provider request limits."""

import time

from fastapi import APIRouter, Request

from .. import limits, usage_store
from .common import DASHBOARD, tx

router = APIRouter()


@router.get("/limits", dependencies=DASHBOARD)
def read_limits(request: Request):
    """Pool slots in use and each provider's rpm window, cooldown and tok/s. No keys, no bodies."""
    with tx(request) as conn:
        return {"now": time.time(),  # cooldown_until is on this clock, not the browser's.
                "pools": limits.pool_usage(conn),
                "providers": usage_store.provider_limits(conn, request.app.state.limits)}
