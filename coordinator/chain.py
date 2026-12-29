"""Review chain: developer -> tester -> contrarian, queued as each task finishes.

The chain is on for a run when its spec carries `orchestration` (written by
POST /runs when auto_fan_out and chain_reviews are both true). Both reviewers are
ordinary review tasks (payload.review, parent_task_id), so the existing rework
path applies: a FAIL from either sends the *developer* task back with the critique,
counts against runs.max_retries, and re-queues the stale reviews. The run is only
`completed` once every task, including the contrarian, is done.
"""

import json

from . import baseline, bug_proof, db, fanout, leases, providers, routing, runtime_keys
from .models import Task, TaskStatus, Verdict

ORDER = ("developer", "tester", "contrarian")
CARRIED = ("sub_loop_id", "goal", "chain_roles")  # Copied from a task to the review it spawns.
_TASK = {
    "tester": ("Act as a tester. Check the work below against the original request: look "
               "for bugs, missed requirements and cases that would fail.\n\n"
               "Original request: "),
    "contrarian": ("Act as a contrarian reviewer. Argue against the work below: find "
                   "weak assumptions, risks and better alternatives, but fail it only "
                   "for a real fault against the original request.\n\nOriginal request: "),
}


def orchestration(conn, run_id: str | None) -> dict | None:
    run = db.run_row(conn, run_id) if run_id else None
    found = json.loads(run["spec"]).get("orchestration") if run else None
    return found if isinstance(found, dict) and found.get("chain_reviews") else None


def validate_routes(conn, role_routing: dict, master_key: str | None) -> None:
    """Reject a bad per-role route when the run is created, not when it is needed."""
    for role, route in role_routing.items():
        found = routing.resolve(conn, route.provider_id, route.preferred_backend, role,
                                route.model)
        if found["provider_id"]:
            runtime_keys.require_usable(conn, found["provider_id"], master_key)


def developer_route(body, run_route: dict, models=()) -> dict:
    """provider_id / preferred_backend / model for the seeded developer task."""
    if "developer" in models:  # leases.create_task takes the first usable entry.
        return {"provider_id": None, "preferred_backend": None, "model": None}
    own = body.role_routing.get("developer")
    if own and (own.provider_id or own.preferred_backend):
        return {"provider_id": own.provider_id, "preferred_backend": own.preferred_backend,
                "model": own.model}
    return {"provider_id": run_route["provider_id"],
            "preferred_backend": body.preferred_backend,
            "model": own.model if own else None}


def next_role(task: Task) -> str | None:
    """The next reviewer after this task, skipping roles its sub-loop did not list."""
    if task.role not in ORDER:
        return None
    wanted = task.payload.get("chain_roles")
    wanted = wanted if isinstance(wanted, list) and wanted else ORDER
    return next((r for r in ORDER[ORDER.index(task.role) + 1:] if r in wanted), None)


def _repo_facts(conn, run, step: str | None = None) -> str:
    """What a reviewer of repo work cannot see in the diff. Without it, reviewers demanded changes to existing
    tests, which the worker refuses, and took a test that was already mended for a failing one."""
    if run["repo_id"] is None or step == bug_proof.TEST:  # The first step of a bug fix says all of it itself.
        return ""
    known = (baseline.read(conn, run["run_id"]) or {}).get("checks", [])
    before = "; ".join(f"{c['name']} {'passed' if c['status'] == 'passed' else 'did not pass'}"
                       + (f" ({', '.join(c['failing'][:5])})" if c["failing"] else "") for c in known)
    return ("\n\nFacts about this work, from the system:\n- The automatic checks listed with the work ran on the whole repo after the "
            "change. \"pytest: passed\" means that every test passes now, also those the diff does not show.\n"
            "- The developer is not allowed to change existing tests or check settings. Never ask for that, and never call a "
            "test failing that the checks passed."
            + ("\n- The test that shows the bug was written and reviewed before this fix. It failed on the old code and passes now "
               "(bug-fixed), and the developer could not change it." if step == bug_proof.FIX else "") + (f"\n- Before this run started: {before}." if before else ""))


def on_done(conn, task: Task, accepted: bool = False) -> None:
    """Call in the transaction that finished `task`; queues the next reviewer.

    accepted: the operator overruled this review's BLOCK (overrides.py)."""
    follow = next_role(task)
    config = orchestration(conn, task.run_id)
    # PASS or WARN moves on; a task with no
    # verdict reached REACH and counts as PASS. FAIL never gets here, BLOCK only when accepted.
    if not follow or not config or not (accepted or task.verdict in (None, Verdict.PASS, Verdict.WARN)):
        return
    # Both reviewers judge the developer's output; a rework FAIL goes to the developer.
    parent_id = task.parent_task_id if task.role == "tester" and task.parent_task_id \
        else task.task_id
    if conn.execute("SELECT 1 FROM tasks WHERE parent_task_id = ? AND role = ?",
                    (parent_id, follow)).fetchone():
        return  # A rework re-queued it already.
    run = db.run_row(conn, task.run_id)
    # The payload points at the output (task id and file name); it never copies it.
    request = task.payload.get("goal") or run["topic"]  # A sub-loop is judged on its own goal.
    ask = bug_proof.review_request(run["topic"], request) if task.bug_step == bug_proof.TEST else _TASK[follow] + request
    payload = {"prompt": ask + fanout.brief_of(conn, task) + _repo_facts(conn, run, leases.get_task(conn, parent_id).bug_step), "review": True,
               "reviews": {"task_id": parent_id, "artifact": f"{parent_id}.json"},
               **{k: task.payload[k] for k in CARRIED if k in task.payload}}
    if follow == "contrarian":
        payload["after_task_id"] = task.task_id  # Waits for the tester, even after rework.
    route = config.get("role_routing", {}).get(follow, {})
    if route.get("model"):
        payload["model"] = route["model"]
    try:
        leases.create_task(conn, f"{follow}: {run['topic']}"[:200], payload,
                           run_id=task.run_id, role=follow, parent_task_id=parent_id,
                           provider_id=route.get("provider_id"),
                           preferred_backend=route.get("preferred_backend"),
                           require_key=False)  # Checked when the run was created.
    except providers.ProviderConflict:
        # The route went bad since creation. Fail the finished task so the run
        # blocks, and unblocking redoes it and tries to queue the review again.
        leases.finish(conn, task.task_id, TaskStatus.FAILED)
        db.add_event(conn, "task.failed", task_id=task.task_id,
                     reason="review could not be queued")
