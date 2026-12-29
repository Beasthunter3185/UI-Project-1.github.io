"""Loop Schema submit / approve / reject. Dashboard token only."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import fanout, plan_view, removal
from ..loop_schema import LoopSchema
from .common import DASHBOARD, tx

router = APIRouter(prefix="/runs/{run_id}/loop-schema", dependencies=DASHBOARD)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=500)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # From GET: approve this plan and no other. Older dashboards send no body.
    digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SchemaStatus(BaseModel):
    run_id: str
    status: str
    schema_: dict | None = Field(default=None, alias="schema")  # As submitted.
    # For the approval card; set by GET (plan_view.py).
    digest: str | None = None
    repo: dict | None = None
    models: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    new_files: dict[str, list[str]] = Field(default_factory=dict)
    proofs: dict[str, list[str]] = Field(default_factory=dict)  # Parts that fix a bug: who judges the test that shows it.
    combine: str = ""  # Who reviews the combined parts; "": nothing is combined.
    take_turns: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True)


def _key(request: Request):
    return request.app.state.settings.master_key


@router.post("", response_model=SchemaStatus, status_code=201)
def submit(run_id: str, body: LoopSchema, request: Request):
    with tx(request) as conn:
        removal.require_present(conn, run_id)
        return SchemaStatus(run_id=run_id, status=fanout.submit(conn, run_id, body, _key(request)))


@router.get("", response_model=SchemaStatus)
def read_status(run_id: str, request: Request):
    with tx(request) as conn:
        held = fanout.stored(conn, run_id)
        return SchemaStatus(run_id=run_id, status=held["status"] if held else "none",
                            schema=held["schema"] if held else None,
                            **plan_view.facts(conn, run_id))


@router.post("/approve", response_model=SchemaStatus)
def approve(run_id: str, request: Request, body: Approval = Approval()):
    with tx(request) as conn:
        removal.require_present(conn, run_id)
        return SchemaStatus(run_id=run_id, status=fanout.approve(
            conn, run_id, _key(request), body.digest))


@router.post("/reject", response_model=SchemaStatus)
def reject(run_id: str, request: Request, body: Decision = Decision()):
    with tx(request) as conn:
        return SchemaStatus(run_id=run_id, status=fanout.reject(conn, run_id, body.note))
