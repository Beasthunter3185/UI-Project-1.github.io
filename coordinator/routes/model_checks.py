"""Try a cloud model, and the results so far. Dashboard token only."""

import asyncio

from fastapi import APIRouter, Request

from .. import providers, runtime_keys
from ..model_check import ModelCheck, TryModel
from .common import DASHBOARD, tx
from .providers import _row

router = APIRouter(dependencies=DASHBOARD)


@router.post("/providers/{provider_id}/try", status_code=202)
async def try_model(provider_id: str, body: TryModel, request: Request) -> dict:
    """Starts a check in the background. Without `model` it tries the provider's default.

    It also works for a disabled provider, so a model can be tried before anything may use it.
    """
    state = request.app.state

    def read():
        with tx(request) as conn:
            return runtime_keys.effective(_row(conn, provider_id))
    row = await asyncio.to_thread(read)
    model = body.model or row["default_model"]
    # Whatever the provider's own switch says: a test must never cost money.
    providers.check_free_only(row["kind"] == providers.Kind.OPENROUTER, row["kind"], model)
    key = runtime_keys.resolve_key(row, state.settings.master_key)
    state.model_checks.start(request.app, row, model, key)
    return {"provider_id": provider_id, "model": model}


@router.get("/model-checks", response_model=list[ModelCheck])
def list_checks(request: Request):
    with tx(request) as conn:
        return request.app.state.model_checks.view(conn)
