"""Loop Schema submit / approve / reject. Dashboard token only."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import fanout
from ..loop_schema import LoopSchema
from .common import DASHBOARD, tx

router = APIRouter(prefix="/runs/{run_id}/loop-schema", dependencies=DASHBOARD)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=500)


class SchemaStatus(BaseModel):
    run_id: str
    status: str


def _key(request: Request):
    return request.app.state.settings.master_key


@router.post("", response_model=SchemaStatus, status_code=201)
def submit(run_id: str, body: LoopSchema, request: Request):
    with tx(request) as conn:
        return SchemaStatus(run_id=run_id, status=fanout.submit(conn, run_id, body, _key(request)))


@router.get("", response_model=SchemaStatus)
def read_status(run_id: str, request: Request):
    with tx(request) as conn:
        return SchemaStatus(run_id=run_id, status=fanout.status(conn, run_id) or "none")


@router.post("/approve", response_model=SchemaStatus)
def approve(run_id: str, request: Request):
    with tx(request) as conn:
        return SchemaStatus(run_id=run_id, status=fanout.approve(conn, run_id, _key(request)))


@router.post("/reject", response_model=SchemaStatus)
def reject(run_id: str, request: Request, body: Decision = Decision()):
    with tx(request) as conn:
        return SchemaStatus(run_id=run_id, status=fanout.reject(conn, run_id, body.note))
