"""Provider registry endpoints. Dashboard token only."""

from fastapi import APIRouter, HTTPException, Query, Request, Response

from .. import leases, model_catalog, providers, runtime_keys, usage_store
from ..providers import (Provider, ProviderCreate, ProviderDeleted, ProviderUpdate,
                         TestResult)
from .common import DASHBOARD, tx

router = APIRouter(prefix="/providers", dependencies=DASHBOARD)


def _row(conn, provider_id: str):
    row = providers.get_row(conn, provider_id)
    if row is None:
        raise leases.NotFound("unknown provider")
    return row


@router.post("", response_model=Provider, status_code=201)
def create_provider(body: ProviderCreate, request: Request):
    with tx(request) as conn:
        return providers.create(conn, request.app.state.settings.master_key, body)


@router.get("", response_model=list[usage_store.ProviderTelemetry])
def list_providers(request: Request):
    with tx(request) as conn:
        return usage_store.provider_list(conn)


@router.patch("/{provider_id}", response_model=Provider)
def update_provider(provider_id: str, body: ProviderUpdate, request: Request):
    with tx(request) as conn:
        row = _row(conn, provider_id)
        return providers.update(conn, request.app.state.settings.master_key, row, body)


@router.delete("/{provider_id}", response_model=ProviderDeleted)
def delete_provider(provider_id: str, request: Request):
    """Removes the row and any RAM key. An env-backed key is not ours to delete."""
    with tx(request) as conn:
        row = _row(conn, provider_id)
        state = runtime_keys.key_state(row)
        conn.execute("DELETE FROM providers WHERE provider_id = ?", (provider_id,))
    runtime_keys.clear(provider_id, keep_defaults=False)  # After commit: no ghost entry for this id.
    return ProviderDeleted(**state)


@router.post("/{provider_id}/test", response_model=TestResult)
def test_provider(provider_id: str, request: Request):
    with tx(request) as conn:
        row = _row(conn, provider_id)
    # Outside the transaction: a slow provider must not hold the database lock.
    key = runtime_keys.resolve_key(row, request.app.state.settings.master_key)
    return providers.check_key(runtime_keys.effective(row), key,
                               request.app.state.provider_transport)


@router.get("/{provider_id}/models", response_model=model_catalog.ModelList)
def list_models(provider_id: str, request: Request, refresh: bool = False,
                q: str | None = Query(default=None, max_length=80),
                limit: int = Query(default=model_catalog.DEFAULT_LIMIT, ge=1, le=1000)):
    """Live, chat-capable models (5 min cache; refresh=true bypasses it)."""
    with tx(request) as conn:
        row = _row(conn, provider_id)
    # Outside the transaction: a slow provider must not hold the database lock.
    key = runtime_keys.resolve_key(row, request.app.state.settings.master_key)
    try:
        return model_catalog.list_models(
            runtime_keys.effective(row), key, runtime_keys.source(row),
            request.app.state.model_cache, request.app.state.provider_transport,
            refresh=refresh, q=q, limit=limit)
    except model_catalog.CatalogError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/{provider_id}/config", response_model=runtime_keys.ProviderConfig)
def read_config(provider_id: str, request: Request):
    with tx(request) as conn:
        return runtime_keys.view(_row(conn, provider_id))


@router.put("/{provider_id}/config", response_model=runtime_keys.ProviderConfig)
def put_config(provider_id: str, body: runtime_keys.ConfigUpdate, request: Request):
    """In memory only: lost on restart, never written to disk."""
    with tx(request) as conn:
        row = _row(conn, provider_id)
        runtime_keys.apply(row, body)
        return runtime_keys.view(row)


@router.delete("/{provider_id}/credentials", status_code=204)
def delete_credentials(provider_id: str, request: Request, keep_defaults: bool = True):
    """Idempotent: clears the runtime key (and base_url / default_model unless kept)."""
    with tx(request) as conn:
        _row(conn, provider_id)
    runtime_keys.clear(provider_id, keep_defaults)
    return Response(status_code=204)
