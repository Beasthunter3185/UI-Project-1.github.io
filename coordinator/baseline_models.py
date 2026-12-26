"""What a worker reports about the checks on a run's starting commit. Pure: the worker imports it."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .gate_models import CheckName, CheckStatus, FullSha

Text = Annotated[str, StringConstraints(max_length=300)]


class BaselineCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: CheckName
    status: CheckStatus
    failing: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=30)
    summary: Text = ""  # The last line of the run, such as "1 failed in 0.09s".


class BaselineReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str
    lease_id: str
    base_sha: FullSha
    subject: Text = ""
    committed_at: float | None = None
    checks: list[BaselineCheck] = Field(max_length=8)
