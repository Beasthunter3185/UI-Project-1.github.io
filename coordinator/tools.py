"""Which tools the agents may use. Tools live on the PCs (worker_node/tools.py): a worker reports
what its owner installed, the operator switches tools on per repo, and a run keeps the choice it
was approved with. Switching one off counts from the next task on; switching one on, for new runs.
Functions take a connection inside Database.transaction().
"""

import json
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from . import db
from .errors import LeaseError
from .tool_ids import ToolId


class _Reported(BaseModel):
    """What a worker says about a tool. Its words are shown, never acted on."""

    id: ToolId
    name: str = Field(min_length=1, max_length=60)
    where: str = Field(default="", max_length=120)
    sends_out: bool = True
    functions: list[Annotated[str, StringConstraints(max_length=80)]] = Field(default_factory=list, max_length=12)


class Tool(_Reported):
    nodes: list[str]  # The PCs that have it.


def offered(conn) -> list[Tool]:
    from .enroll import hidden  # Lazy: enroll builds on leases.
    gone = hidden(conn)
    found: dict[str, Tool] = {}
    for row in conn.execute("SELECT node_id, hardware FROM nodes ORDER BY node_id").fetchall():
        if row["node_id"] in gone:
            continue
        told = json.loads(row["hardware"]).get("tools")
        for raw in told[:50] if isinstance(told, list) else []:
            try:
                tool = _Reported.model_validate(raw)
            except ValidationError:
                continue
            known = found.get(tool.id)
            if known is None:
                found[tool.id] = Tool(**tool.model_dump(), nodes=[row["node_id"]])
                continue
            known.nodes.append(row["node_id"])
            known.sends_out = known.sends_out or tool.sends_out
            if tool.where not in known.where.split(", "):  # Same id, another place: say both.
                known.where = f"{known.where}, {tool.where}"[:240]
    return list(found.values())


def set_for_repo(conn, repo, wanted: list[str]) -> None:
    wanted = sorted(set(wanted))
    before = json.loads(repo["tools"])
    unknown = set(wanted) - set(before) - {t.id for t in offered(conn)}
    if unknown:
        raise LeaseError(f"no PC has this tool: {', '.join(sorted(unknown))}")
    conn.execute("UPDATE repos SET tools = ? WHERE repo_id = ?", (json.dumps(wanted), repo["repo_id"]))
    db.add_event(conn, "repo.tools", repo_id=repo["repo_id"], tools=wanted)


def for_run(run, repo) -> list[str]:
    """Approved with the run, and still switched on."""
    allowed = set(json.loads(repo["tools"]))
    return [t for t in json.loads(run["tools"]) if t in allowed]


def describe(conn, ids: list[str]) -> list[dict]:
    """For the approval card. A tool no PC reports now is still named."""
    known = {t.id: t for t in offered(conn)}
    return [{"id": i, "name": known[i].name, "where": known[i].where, "sends_out": known[i].sends_out}
            if i in known else {"id": i, "name": i, "where": "", "sends_out": True} for i in ids]
