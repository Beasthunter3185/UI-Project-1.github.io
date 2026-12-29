"""What the assistant lets a PC do for it: look into a repo or into a folder the owner allowed there.

Each job is a task without a run for a PC whose worker says it can (`desk` in its profile). Its result becomes one
more look of the message (assistant.py). Which folders exist is decided on the PC, in its panel; here only their
names are known. A folder counts as a private repo everywhere: only a model on a PC may read what is in it.
Functions take a connection inside Database.transaction().
"""

import json
import time

from . import db, leases, node_load, repos, schematics
from .assistant_looks import Found, Line, NotFound
from .errors import LeaseError
from .models import NODE_ONLINE_TTL_SECONDS, DeskJob, Stage, Task, TaskStatus, Verdict
from .requests import DeskState
from .role_models import LOCAL

WAIT_SECONDS = 180  # A PC may be in the middle of a long step. After this the model answers without.
KEEP = 4000         # Characters of a result that stay in the chat once the answer is there.
KINDS = {"list_folder": "list", "read_file": "read", "search": "search"}

# SQL for a claim: tasks aliased t; parameters: node_id three times.
CLAIMABLE = ("NOT EXISTS (SELECT 1 FROM desk_jobs j WHERE j.task_id = t.task_id AND (IFNULL(j.node_id, ?) != ? OR j.level > "
             "IFNULL((SELECT json_extract(d.hardware, '$.desk') FROM nodes d WHERE d.node_id = ?), 0)))")


def ready(conn) -> dict[str, dict]:
    """The PCs that could do such a job now, with their hardware profile."""
    rows = conn.execute("SELECT node_id, hardware FROM nodes WHERE compute_enabled = 1 AND last_seen > ? AND "
                        "json_extract(hardware, '$.desk') >= 1 ORDER BY node_id", (time.time() - NODE_ONLINE_TTL_SECONDS,))
    return {r["node_id"]: json.loads(r["hardware"]) for r in rows}


def _names(value) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def held(app, nodes: dict[str, dict]) -> dict[str, list[str]]:
    """The repo folders of each PC: what it said at its last claim, else when it started."""
    return {n: app.state.repo_folders.get(n) or _names(hardware.get("repos")) for n, hardware in nodes.items()}


def folder_id(node_id: str, name: str) -> str:
    return f"folder:{node_id}:{name}"  # No repo has such an id, and an unknown repo is private.


def list_repos(conn, app) -> Found:
    nodes, lines, known, private = ready(conn), [], set(), None
    where = held(app, nodes)
    for repo in repos.list_all(conn):
        known.add(repo.root_path)
        on = [n for n, names in where.items() if repo.root_path in names]
        last = conn.execute("SELECT stage, updated_at FROM runs WHERE repo_id = ? AND removed_at IS NULL "
                            "ORDER BY updated_at DESC LIMIT 1", (repo.repo_id,)).fetchone()
        text = f"- {repo.name}: branch {repo.default_branch}, " + (f"on {', '.join(on)}" if on else "on no PC that is on now")
        text += ", cloud reviewers may read it" if repo.allow_cloud_review else ", private"
        text += f", its own checks: {', '.join(repo.project_checks)}" if repo.project_checks else ""
        text += f", last run {last['stage']}" if last else ", no runs yet"
        lines.append(Line(text=text, repo=repo.repo_id, public="- a private repo"))
        private = private or (None if repo.allow_cloud_review else repo.repo_id)
    for node, hardware in nodes.items():
        for name in where[node]:
            if name not in known:
                private = private or folder_id(node, name)
                lines.append(Line(text=f"- {name}: a git repo on {node} that is not added here yet (Settings, GitHub), so I cannot look into it",
                                  repo=folder_id(node, name), public="- a repo that is not added yet"))
        for name in _names(hardware.get("folders")):
            private = private or folder_id(node, name)
            lines.append(Line(text=f"- {name}: an allowed folder on {node}, not a repo", repo=folder_id(node, name),
                              public="- an allowed folder on a PC"))
    if not nodes:
        lines.append(Line(text="No PC with an up-to-date worker is on, so folders and repos on the PCs are not listed and cannot be read."))
    return Found(lines=lines or [Line(text="No repos, and no allowed folders. Repos are added under Settings, GitHub; folders on the PC itself, in Agent Worker.")],
                 about=private)


def repo_named(conn, name: str):
    return conn.execute("SELECT * FROM repos WHERE lower(name) = lower(?) OR root_path = ? ORDER BY lower(name) = lower(?) DESC",
                        (name, name, name)).fetchone()


def place(conn, name: str, chat_id: str) -> tuple[dict, str, str | None]:
    """What a name means: (fields for DeskJob, its id for privacy, the PC if it is only there)."""
    nodes, repo = ready(conn), repo_named(conn, name)
    if repo:
        space = workspaces.current(conn, chat_id, repo["repo_id"])
        if space and space["head_sha"]:  # What this chat changed is what it sees.
            if space["node_id"] not in nodes:
                raise NotFound(f"the changed files are on {space['node_id']}, which is off now")
            return {"repo": repo["root_path"], "ref": space["branch"]}, repo["repo_id"], space["node_id"]
        if not nodes:
            raise NotFound("no PC with an up-to-date worker is on, so nothing can be read there; its compute is turned on under Nodes")
        return {"repo": repo["root_path"], "ref": repo["default_branch"]}, repo["repo_id"], None
    on = [(node, x) for node, hardware in nodes.items() for x in _names(hardware.get("folders")) if x.lower() == name.lower()]
    if not on:
        raise NotFound("there is no repo or allowed folder of that name on a PC that is on; list_repos shows them")
    if len(on) > 1:
        raise NotFound(f"several PCs have a folder of that name ({', '.join(n for n, _ in on)}); it needs a different name on one of them")
    return {"folder": on[0][1]}, folder_id(*on[0]), on[0][0]


def start(conn, app, message, command: str, fields: dict) -> Found | None:
    """Queue the job. Something to tell the model instead, if it cannot be done."""
    try:
        where, about, node_id = place(conn, fields["place"], message["chat_id"])
    except NotFound as exc:
        return Found(lines=[Line(text=f"Not found: {exc}.")])
    job = DeskJob(kind=KINDS[command], **where, **{k: v for k, v in fields.items() if k != "place"})
    queue(conn, message, command, fields, job, about, node_id)
    return None


def queue(conn, message, command: str, fields: dict, job: DeskJob, about: str, node_id: str | None, level: int = 1,
          workspace_id: str | None = None) -> None:
    """message None: no answer waits for it (workspaces.finish)."""
    task = leases.create_task(conn, "assistant looks", {"prompt": ""}, preferred_backend=LOCAL)
    if job.repo:  # Only a PC that has it may claim this (repos.CLAIMABLE).
        conn.execute("UPDATE tasks SET repo_id = ? WHERE task_id = ?", (about, task.task_id))
    db._insert(conn, "desk_jobs", {"message_id": message and message["message_id"], "workspace_id": workspace_id, "command": command, "fields": json.dumps(fields), "about": about,
                                   "request": job.model_dump_json(), "node_id": node_id, "level": level, "task_id": task.task_id,
                                   "created_at": time.time()})
    if message:
        conn.execute("UPDATE assistant_messages SET task_id = ? WHERE message_id = ?", (task.task_id, message["message_id"]))


def of_task(conn, task_id: str):
    return conn.execute("SELECT * FROM desk_jobs WHERE task_id = ? AND status = 'pending'", (task_id,)).fetchone()


def job(conn, task: Task | None) -> DeskJob | None:
    row = of_task(conn, task.task_id) if task else None
    return row and DeskJob.model_validate_json(row["request"])


def _end(conn, row, status: str, text: str, state: DeskState | None = None) -> dict:
    """The look this job became."""
    if row["workspace_id"]:
        workspaces.report(conn, row["workspace_id"], row["command"], status == "done", text, state)
    conn.execute("UPDATE desk_jobs SET status = ?, finished_at = ? WHERE job_id = ?", (status, time.time(), row["job_id"]))
    line = Line(text=schematics.scrub(text), repo=row["about"])
    look = {"command": row["command"], "fields": json.loads(row["fields"]), "about": row["about"], "lines": [line.model_dump()]}
    if row["workspace_id"]:
        look["ok"] = status == "done" and state is not None and (state.check is None or state.check.status == "passed")
    return look


def finish(conn, task_id: str, node_id: str, lease_id: str, results: str, state: DeskState | None = None) -> dict:
    leases.require_running(conn, task_id, node_id, lease_id)
    row = of_task(conn, task_id)
    if row is None:
        raise LeaseError("this task is not a look of the assistant")
    look = _end(conn, row, "done", results, state)
    conn.execute("UPDATE tasks SET stage = ?, verdict = ? WHERE task_id = ?", (Stage.REACH, Verdict.PASS, task_id))
    leases.finish(conn, task_id, TaskStatus.DONE)
    return look


def give_up(conn, task: Task, reason: str) -> dict | None:
    """The look to go on with. None: the task is not such a job."""
    row = of_task(conn, task.task_id)
    if row is None:
        return None
    if task.status in (TaskStatus.QUEUED, TaskStatus.LEASED):
        leases.finish(conn, task.task_id, TaskStatus.FAILED)
        db.add_event(conn, "task.failed", task_id=task.task_id, reason=reason[:200])
    return _end(conn, row, "failed", f"That did not work: {reason[:300]}")


def _held_up(conn) -> str:
    """What the PCs themselves say (node_load.py), so that the owner knows what to do."""
    loads = {r["node_id"]: node_load.read(r["load"]) for r in conn.execute("SELECT node_id, load FROM nodes") if r["node_id"] in ready(conn)}
    said = [f"{node}: {load.waiting}" for node, load in loads.items() if load and load.waiting]
    return f" ({'; '.join(said)})" if said else ""


def overdue(conn) -> list[tuple[Task, str]]:
    """Jobs no PC will do any more, and why."""
    out = []
    for row in conn.execute("SELECT * FROM desk_jobs WHERE status = 'pending'").fetchall():
        task = leases.get_task(conn, row["task_id"])
        if task.status in (TaskStatus.DONE, TaskStatus.FAILED):
            out.append((task, "the PC sent no result"))
        elif task.status == TaskStatus.QUEUED and row["created_at"] < time.time() - WAIT_SECONDS:
            out.append((task, "no PC that has this was free in time" + _held_up(conn)))
        elif task.status == TaskStatus.QUEUED and not ready(conn):
            out.append((task, "the PC went offline or was switched off"))
    return out


def shortened(looks: list[dict]) -> list[dict]:
    """For the finished message: the full text was only for the answer."""
    out = []
    for look in looks:
        lines = [{**x, "text": x["text"][:KEEP] + "\n[the rest is not kept]"} if len(x["text"]) > KEEP else x for x in look["lines"]]
        out.append({**look, "lines": lines} if look["command"] in KINDS or look["about"] else look)
    return out


from . import workspaces  # noqa: E402  (they use each other)
