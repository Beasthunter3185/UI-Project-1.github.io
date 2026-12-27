"""Putting the parts of a repo plan together: which commits a PC must merge, and the last task.

An approved plan with two or more parts gets one more task, `combined`, that waits for all of
them. The PC merges the parts' verified commits with git, runs the run's checks on the whole and
hands the result to one reviewer. A conflict or a failing check is repaired by the developer model
like any rejected attempt. A part that depends on several others starts from their merge, made the
same way. The coordinator only names commits; it never runs git.
Functions take a connection inside Database.transaction().
"""

import json

from . import db
from .errors import LeaseError
from .gate_models import Merge

PART = "combined"  # Reserved as a part's name in a repo plan.
KEY = "combine"    # On the stored plan, so it is part of the approval digest.
# SQL for a claim (tasks aliased t, nodes aliased n): older workers cannot merge.
CAN_MERGE = ("(IFNULL(json_array_length(t.payload, '$.depends_on'), 0) < 2 "
             "OR json_extract(n.hardware, '$.repo_merge') = 1)")
PROMPT = ("All parts of this plan are finished and were merged into one branch. Make them work "
          "together: change only what is needed for that, and keep what every part added.")


def wanted(run, schema) -> bool:
    return run["repo_id"] is not None and len(schema.sub_loops) > 1


def spec(topic: str, schema) -> tuple[dict, list[str] | None]:
    """(payload, allowed_files) of the last task. It may touch the files the parts could touch."""
    roles = {role for sub in schema.sub_loops for role in sub.roles}
    reviewer = next((r for r in ("tester", "contrarian") if r in roles), None)
    lists = [sub.brief.files if sub.brief else [] for sub in schema.sub_loops]
    files = list(dict.fromkeys(f for files in lists for f in files)) if all(lists) else None
    goals = "\n".join(f"- {sub.sub_loop_id}: {sub.goal}" for sub in schema.sub_loops)
    goal = (f"{topic}\n\nThe parts below were each reviewed and are now merged. Judge only what their own "
            f"reviews could not see: whether the parts fit together and the whole does what was asked.\n{goals}")
    return ({"prompt": f"{topic}\n\n{PROMPT}\n\nThe parts:\n{goals}", "goal": goal, "sub_loop_id": PART,
             "chain_roles": ["developer", *([reviewer] if reviewer else [])],
             "depends_on": [sub.sub_loop_id for sub in schema.sub_loops]},
            files[:40] if files and len(files) <= 40 else None)


def is_combined(task) -> bool:
    return task.repo_id is not None and task.payload.get("sub_loop_id") == PART


def verified(conn, task) -> str:
    """The commit of a finished part that passed its checks."""
    found = conn.execute("SELECT head_sha FROM gate_results WHERE task_id = ? AND attempt = ? LIMIT 1",
                         (task["task_id"], task["attempt"])).fetchone()
    if not found:
        raise LeaseError("the sub-loop this one depends on has no verified commit")
    return found["head_sha"]


def merges(conn, task) -> list[Merge]:
    """What the PC must merge before this task's work starts, in plan order."""
    needs = task.payload.get("depends_on") or []
    if len(needs) < 2:
        return []
    rows = {json.loads(r["payload"]).get("sub_loop_id"): r
            for r in db.task_rows_for_run(conn, task.run_id) if r["repo_id"]}
    if any(part not in rows for part in needs):
        raise LeaseError("a part this one depends on is missing")
    order = sorted(needs, key=lambda part: (rows[part]["created_at"], needs.index(part)))
    return [Merge(part=part, sha=verified(conn, rows[part])) for part in order]
