"""Which of a repo's own checks ("project:test") the PCs offer. Their commands stay on the PC (worker_node/projects.py); a
worker reports only names, and whether the repo's code may run nowhere but in its separate Linux box. Functions take a
connection inside Database.transaction().
"""

import json

from pydantic import BaseModel, Field, ValidationError

from .errors import LeaseError
from .gate_models import PROJECT, RUNS_CODE, CheckSpec, Repo

MOST = 4  # As many as a policy holds.
# SQL for a claim (repos.CLAIMABLE): the PC (n) has every own check that the run (r) of this repo (rp) asks for.
CAN_CHECK = ("NOT EXISTS (SELECT 1 FROM json_each(r.stop_hook_policy, '$.checks') need "
             "WHERE json_extract(need.value, '$.name') LIKE 'project:%' AND NOT EXISTS "
             "(SELECT 1 FROM json_each(n.hardware, '$.projects') p, json_each(p.value, '$.checks') has "
             "WHERE p.key = rp.root_path AND 'project:' || has.value = json_extract(need.value, '$.name')))")


class _Reported(BaseModel):
    checks: list[str] = Field(default_factory=list, max_length=MOST)
    apart: bool = False
    one: bool = False  # It can run one test file alone.


def offers(conn, folder: str) -> dict[str, _Reported]:
    """PC: what it says about this repo folder. Its words are free-form, so be lenient."""
    from .enroll import hidden  # Lazy: enroll builds on leases.
    gone, found = hidden(conn), {}
    for row in conn.execute("SELECT node_id, hardware FROM nodes ORDER BY node_id"):
        told = json.loads(row["hardware"]).get("projects")
        if row["node_id"] in gone or not isinstance(told, dict) or folder not in told:
            continue
        try:
            said = _Reported.model_validate(told[folder])
            said.checks = [CheckSpec(name=PROJECT + c).name for c in said.checks]
        except ValidationError:
            continue
        found[row["node_id"]] = said
    return found


def names(conn, folder: str) -> list[str]:
    """In the order the PC's owner wrote them."""
    return list(dict.fromkeys(c for said in offers(conn, folder).values() for c in said.checks))


def add(conn, repo: Repo) -> Repo:
    said = offers(conn, repo.root_path)
    return repo.model_copy(update={"project_checks": list(dict.fromkeys(c for s in said.values() for c in s.checks)),
                                   "apart": any(s.apart for s in said.values())})


def require(conn, repo, wanted: list[str]) -> None:
    """Raises if no PC could run these checks for this repo."""
    said, own = offers(conn, repo["root_path"]), {c for c in wanted if c.startswith(PROJECT)}
    if own and not any(own <= set(s.checks) for s in said.values()):
        raise LeaseError(f"no PC offers {', '.join(sorted(own))} for {repo['name']}; its owner sets that up in Agent Worker, step 10")
    if any(s.apart for s in said.values()) and (inside := [c for c in wanted if c in RUNS_CODE]):
        raise LeaseError(f"the code of {repo['name']} runs only in a separate Linux box, so {', '.join(inside)} cannot be used; choose its own checks")


def usual(conn, folder: str, saved: list[str]) -> list[str]:
    """What to run if nobody chose: the repo's own checks if it has some, else the saved ones."""
    return names(conn, folder)[:MOST] or saved
