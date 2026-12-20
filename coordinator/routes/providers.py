"""Provider registry endpoints. Dashboard token only."""

from fastapi import APIRouter, Request, Response

from .. import leases, providers
from ..providers import Provider, ProviderCreate, ProviderUpdate, TestResult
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


@router.get("", response_model=list[Provider])
def list_providers(request: Request):
    with tx(request) as conn:
        return providers.list_all(conn)


@router.patch("/{provider_id}", response_model=Provider)
def update_provider(provider_id: str, body: ProviderUpdate, request: Request):
    with tx(request) as conn:
        row = _row(conn, provider_id)
        return providers.update(conn, request.app.state.settings.master_key, row, body)


@router.delete("/{provider_id}", status_code=204)
def delete_provider(provider_id: str, request: Request):
    with tx(request) as conn:
        _row(conn, provider_id)
        conn.execute("DELETE FROM providers WHERE provider_id = ?", (provider_id,))
    return Response(status_code=204)


@router.post("/{provider_id}/test", response_model=TestResult)
def test_provider(provider_id: str, request: Request):
    with tx(request) as conn:
        row = _row(conn, provider_id)
    # Outside the transaction: a slow provider must not hold the database lock.
    key = providers.decrypt_key(request.app.state.settings.master_key, row["api_key_enc"])
    return providers.check_key(row, key, request.app.state.provider_transport)
