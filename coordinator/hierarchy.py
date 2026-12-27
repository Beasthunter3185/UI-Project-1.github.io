"""Model hierarchies: which entry of a role's ordered list a task uses, and when it moves on.

This is the one place where work may go to another provider by itself, and only along a list
the operator wrote. The run keeps the list in spec.role_models; a sub-loop may bring its own
in the loop schema. Both are read here and never put in a task's payload.

A task starts at the first entry that can run now. It moves down when a model cannot answer
(retired id, error, empty or cut-off reply, cooldown, no key), never because of what an
answer said. Each new attempt starts at the top again.

A reviewer role may take turns instead (spec.take_turns): a part starts at the entry with the
largest share of its day left (allowance.py) and keeps it over its attempts, because a new
reviewer each round would raise new objections. It moves for the same reasons, to an entry not
yet tried in this attempt (tasks.tried). At the end of the list the ordinary
rules apply: retry, hold or block.

Functions take a connection inside Database.transaction().
"""

import json
import time

from . import allowance, db, providers, repos, routing, runtime_keys
from .models import NODE_ONLINE_TTL_SECONDS, TaskStatus

KEY = "role_models"
TURNS = "take_turns"  # Roles whose list is shared out instead of walked from the top.
READY, WAITING = "ready", "waiting"


def wanted(run, role: str | None, payload: dict) -> list[dict]:
    """The role's list for this task: its sub-loop's own, else the run's, else empty."""
    spec = json.loads(run["spec"]) if run else {}
    held = (spec.get("loop_schema") or {}).get("schema") or {}
    sub_loop = payload.get("sub_loop_id")
    for sub in held.get("sub_loops", []) if sub_loop else []:
        if sub["sub_loop_id"] == sub_loop and (sub.get(KEY) or {}).get(role):
            return sub[KEY][role]
    found = spec.get(KEY)
    return (found.get(role) or []) if isinstance(found, dict) else []


def turns(run, role: str | None) -> bool:
    return run is not None and role in json.loads(run["spec"]).get(TURNS, ())


def check(conn, role: str, choice: dict, repo=None) -> dict:
    """The routing columns for one entry, or ProviderConflict saying why it is not allowed."""
    route = routing.resolve(conn, choice["provider_id"], None, role, choice.get("model"))
    if route["provider_id"]:
        # Whatever the provider's own switch says, a list must never start to cost money.
        if route["kind"] == providers.Kind.OPENROUTER and not providers.is_free_model(route["model"]):
            raise providers.ProviderConflict("model lists take only free OpenRouter models "
                                             "(':free' or 'openrouter/free')")
        if repo is not None:
            repos.check_cloud(repo, review=role != "developer")
    return route


def validate(conn, models: dict, repo=None) -> None:
    """Refuse a list with an entry that could not be used, naming the entry."""
    for role, choices in models.items():
        for place, choice in enumerate(choices, 1):
            try:
                check(conn, role, choice, repo)
            except providers.ProviderConflict as exc:
                raise providers.ProviderConflict(f"{role} model {place}: {exc}") from None


def _worker_ready(conn, role: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM nodes n JOIN node_roles r USING (node_id) WHERE n.compute_enabled = 1 "
        "AND n.last_seen > ? AND r.role = ? AND r.approved = 1 AND n.node_id != ? LIMIT 1",
        (time.time() - NODE_ONLINE_TTL_SECONDS, role, routing.CLOUD_NODE)).fetchone() is not None


def _state(conn, role: str, choice: dict, repo, cooling) -> str | None:
    """READY, WAITING (would run later) or None (cannot be used)."""
    try:
        route = check(conn, role, choice, repo)
    except providers.ProviderConflict:
        return None
    if not route["provider_id"]:
        return READY if _worker_ready(conn, role) else WAITING
    if runtime_keys.source(providers.get_row(conn, route["provider_id"])) == "none":
        return None
    return WAITING if route["provider_id"] in cooling else READY


def pick(conn, role: str, choices: list[dict], repo=None, cooling=(), wait: bool = True, share=False):
    """The first entry that can run now, else (if wait) the first that could later, else None."""
    choices = allowance.spread(conn, choices) if share else choices
    states = [(_state(conn, role, c, repo, cooling), c) for c in choices]
    ready = next((c for state, c in states if state == READY), None)
    return ready or (next((c for state, c in states if state == WAITING), None) if wait else None)


def repo_of(conn, run):
    return repos.row(conn, run["repo_id"]) if run["repo_id"] else None


def _with_model(payload: dict, choice: dict) -> dict:
    rest = {k: v for k, v in payload.items() if k != "model"}
    return {**rest, "model": choice["model"]} if choice.get("model") else rest


def first(conn, run_id: str | None, role: str | None, payload: dict):
    """(provider_id, payload) for a new task with no route of its own, or None if no list."""
    run = db.run_row(conn, run_id) if run_id else None
    choices = wanted(run, role, payload)
    if not choices:
        return None
    choice = pick(conn, role, choices, repo_of(conn, run), share=turns(run, role))
    if choice is None:
        raise providers.ProviderConflict(f"no model in the {role} list can be used now")
    return choice["provider_id"], _with_model(payload, choice)


def _name(choice: dict) -> list:
    return [choice["provider_id"], choice.get("model")]


def _place(choices: list[dict], task) -> int | None:
    current = (task.provider_id or routing.LOCAL, task.payload.get("model"))
    return next((i for i, c in enumerate(choices)
                 if (c["provider_id"], c.get("model")) == current), None)


def _move(conn, task, choice: dict, reason: str) -> None:
    route = check(conn, task.role, choice)
    conn.execute(
        "UPDATE tasks SET provider_id = ?, kind = ?, model = ?, backend = ?, payload = ?, "
        "outages = 0, not_before = NULL WHERE task_id = ?",
        (route["provider_id"], route["kind"], route["model"], route["backend"],
         json.dumps(_with_model(task.payload, choice)), task.task_id))
    db.add_event(conn, "task.model_changed", task_id=task.task_id, run_id=task.run_id,
                 role=task.role, from_model=task.model, to_model=route["model"],
                 to_backend=route["backend"], reason=reason[:300])


def _tried(conn, task) -> list:
    return json.loads(conn.execute("SELECT tried FROM tasks WHERE task_id = ?",
                                   (task.task_id,)).fetchone()[0] or "[]")


def below(conn, task, cooling=(), wait: bool = True, fits=None) -> dict | None:
    """The next usable entry: after the task's current one, or with turns any not tried yet."""
    run = db.run_row(conn, task.run_id) if task.run_id else None
    choices = wanted(run, task.role, task.payload)
    place = _place(choices, task)
    if place is None:
        return None  # No list, or the task was given a route of its own.
    share, left = turns(run, task.role), choices[place + 1:]
    if share:
        seen = _tried(conn, task)
        left = [c for i, c in enumerate(choices) if i != place and _name(c) not in seen]
    left = [c for c in left if fits is None or fits(c)]
    return pick(conn, task.role, left, repo_of(conn, run), cooling, wait, share)


def step(conn, task, reason: str, cooling=(), wait: bool = True, fits=None) -> bool:
    """Move a task to the next usable entry and queue it. False: the list has no more.

    It costs no retry: a list is short and is only walked downwards within one attempt.
    fits: a test an entry must pass, such as model_check.fits.
    """
    from . import leases  # Imported here: leases itself uses this module.
    choice = below(conn, task, cooling, wait, fits)
    if choice is None:
        return False
    if task.status == TaskStatus.LEASED:
        lease = conn.execute("SELECT * FROM leases WHERE task_id = ?", (task.task_id,)).fetchone()
        leases.requeue(conn, lease, "model_changed")
    here = [task.provider_id or routing.LOCAL, task.payload.get("model")]
    conn.execute("UPDATE tasks SET tried = ? WHERE task_id = ?",
                 (json.dumps([*_tried(conn, task), here]), task.task_id))
    _move(conn, task, choice, reason)
    return True


def restart(conn, task) -> None:
    """A new attempt of a queued task begins at the top of its list again. With turns it stays
    with the model that knows the work, unless that can no longer be used."""
    conn.execute("UPDATE tasks SET tried = NULL WHERE task_id = ?", (task.task_id,))
    run = db.run_row(conn, task.run_id) if task.run_id else None
    choices = wanted(run, task.role, task.payload)
    place = _place(choices, task)
    share, repo = turns(run, task.role), repo_of(conn, run)
    if place is None or (share and _state(conn, task.role, choices[place], repo, ())):
        return
    choice = pick(conn, task.role, choices, repo, share=share)
    if choice is not None and choice != choices[place]:
        _move(conn, task, choice, "new attempt")


def unstick(conn, cooling=()) -> int:
    """Queued cloud tasks whose provider cannot serve them now move on, if their list allows.

    Reaching the per-minute request limit is not a reason: that clears within a minute.
    """
    from . import leases
    moved = 0
    for row in conn.execute(
            "SELECT t.* FROM tasks t JOIN runs r ON r.run_id = t.run_id "
            "WHERE t.status = 'queued' AND t.provider_id IS NOT NULL AND r.stage != 'BLOCKED' "
            "AND r.removed_at IS NULL "
            f"AND instr(r.spec, '\"{KEY}\"') > 0").fetchall():
        task = leases.to_task(row)
        run = db.run_row(conn, task.run_id)
        choices = wanted(run, task.role, task.payload)
        place = _place(choices, task)
        if place is not None and _state(conn, task.role, choices[place], repo_of(conn, run),
                                        cooling) != READY:
            moved += step(conn, task, "provider cannot take it now", cooling, wait=False)
    return moved
