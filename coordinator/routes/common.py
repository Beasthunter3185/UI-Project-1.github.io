"""Dependency lists and the transaction shortcut shared by the route modules."""

from fastapi import Depends, Request

from ..auth import require_any, require_dashboard, require_worker

WORKER = [Depends(require_worker)]
DASHBOARD = [Depends(require_dashboard)]
ANY_ROLE = [Depends(require_any)]


def tx(request: Request):
    return request.app.state.db.transaction()
