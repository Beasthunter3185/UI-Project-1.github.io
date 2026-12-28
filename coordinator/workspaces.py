"""A copy of a repo in which one chat of the assistant may change files (docs/assistant.md).

It is a branch on one PC, made from the repo's main branch. The operator's own folder is not touched until they press
Keep, which merges that branch, or nothing at all if something of theirs is in the way. Throw away deletes the branch.
The coordinator never runs git: a PC does each step as a desk job of level 2 (worker_node/workspace.py) and reports.
Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid

from pydantic import BaseModel, Field

from . import db, desk, repos
from .assistant_looks import NotFound as NothingThere
from .errors import LeaseError, NotFound
from .gate_models import FullSha
from .requests import DeskJob, DeskState

LEVEL = 2
NO_APP = "starting this app is not allowed on {}; its owner does that in Agent Worker, step 9"
CLOSED = ("kept", "dropped")
_TESTS = ("test", "tests", "__tests__", "conftest.py")


class Kept(BaseModel):
    head_sha: FullSha  # What the operator saw. If the assistant changed more in the meantime, nothing is kept.


class Entry(BaseModel):
    at: float
    what: str


class Workspace(BaseModel):
    workspace_id: str
    chat_id: str
    repo: str
    node_id: str
    branch: str
    head_sha: str | None
    files: list[dict]
    diff: str
    checks: dict[str, dict] = Field(description="name -> {status, current}: current, if nothing changed since")
    tests_changed: list[str]
    status: str
    reason: str
    picture: str  # Empty, "now", or "old": taken before the last change.
    busy: bool  # The assistant is at work in this chat now.
    log: list[Entry]


def note(conn, row, what: str) -> None:
    db._insert(conn, "assistant_log", {"at": time.time(), "chat_id": row["chat_id"], "workspace_id": row["workspace_id"], "what": what[:500]})


def _set(conn, workspace_id: str, **values) -> None:
    values["updated_at"] = time.time()
    conn.execute(f"UPDATE assistant_workspaces SET {', '.join(f'{k} = ?' for k in values)} WHERE workspace_id = ?", (*values.values(), workspace_id))


def row(conn, workspace_id: str):
    found = conn.execute("SELECT * FROM assistant_workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if found is None:
        raise NotFound("unknown workspace")
    return found


def current(conn, chat_id: str, repo_id: str):
    """The chat's copy of this repo that is neither kept nor thrown away."""
    return conn.execute(f"SELECT * FROM assistant_workspaces WHERE chat_id = ? AND repo_id = ? AND status NOT IN {CLOSED}", (chat_id, repo_id)).fetchone()


def unfinished(conn, chat_id: str) -> bool:
    return conn.execute(f"SELECT 1 FROM assistant_workspaces WHERE chat_id = ? AND head_sha IS NOT NULL AND status NOT IN {CLOSED}", (chat_id,)).fetchone() is not None


def _starts(hardware: dict, repo) -> bool:
    return repo["root_path"] in desk._names(hardware.get("apps"))


def find(conn, app, chat_id: str, name: str, app_needed: bool = False):
    """The chat's copy of the repo with this name; made now if there is none. Only a record: the PC makes the branch
    with the first change that is allowed. Raises NothingThere with a sentence for the model."""
    repo = desk.repo_named(conn, name)
    if repo is None:
        raise NothingThere("files can be changed only in a repo that is added here; list_repos shows them. Allowed folders are for reading")
    found = current(conn, chat_id, repo["repo_id"])
    if found:
        if found["status"] != "open":
            raise NothingThere("the operator is just keeping or throwing away these changes")
        if found["head_sha"]:  # What was changed is on that PC only.
            if found["node_id"] not in desk.ready(conn):
                raise NothingThere(f"the changes are on {found['node_id']}, which is off now")
            if app_needed and not _starts(desk.ready(conn)[found["node_id"]], repo):
                raise NothingThere(NO_APP.format(found["node_id"]))
            return found
    nodes = {n: h for n, h in desk.ready(conn).items() if (h.get("desk") or 0) >= LEVEL}
    on = [n for n, names in desk.held(app, nodes).items() if repo["root_path"] in names]
    if not on:
        raise NothingThere("no PC that is on has this repo and a worker that can change files; it may need an update")
    on.sort(key=lambda n: not _starts(nodes[n], repo))  # A PC that can also start the app is the better home.
    if app_needed and not _starts(nodes[on[0]], repo):
        raise NothingThere(NO_APP.format(on[0]))
    if found:
        if found["node_id"] not in on or (app_needed and not _starts(nodes[found["node_id"]], repo)):
            _set(conn, found["workspace_id"], node_id=on[0])
        return row(conn, found["workspace_id"])
    workspace_id, now = uuid.uuid4().hex[:16], time.time()
    db._insert(conn, "assistant_workspaces", {"workspace_id": workspace_id, "chat_id": chat_id, "repo_id": repo["repo_id"], "node_id": on[0],
                                              "branch": f"wip/{workspace_id}/assistant", "created_at": now, "updated_at": now})
    return row(conn, workspace_id)


def job(conn, space, kind: str, **more) -> DeskJob:
    repo = repos.row(conn, space["repo_id"])
    return DeskJob(kind=kind, repo=repo["root_path"], ref=repo["default_branch"], branch=space["branch"], base=space["base_sha"], **more)


def report(conn, space_id: str, command: str, ok: bool, text: str, state: DeskState | None) -> None:
    """What the PC did in the workspace. Called by desk.py for every job that belongs to one."""
    space = row(conn, space_id)
    if command in ("keep", "drop"):
        done = ok and state is not None and state.done
        if done:
            _set(conn, space_id, status="kept" if command == "keep" else "dropped", reason="", diff="", shot="")
            note(conn, space, f"{'Kept: merged into your folder' if command == 'keep' else 'Thrown away'} on {space['node_id']}")
        else:
            _set(conn, space_id, status="open", reason=text[:500])
            note(conn, space, f"Not {'kept' if command == 'keep' else 'thrown away'}: {text[:300]}")
        return
    if state is None or not ok:
        note(conn, space, f"{command}: nothing changed")
        return
    checks = json.loads(space["checks"])
    if state.check:
        checks[state.check.name] = {"status": state.check.status, "sha": state.head}
        note(conn, space, f"Check {state.check.name}: {state.check.status}")
    elif command == "try_app":
        note(conn, space, f"Started the app and looked at it{': ' + state.what if state.what else ''}")
        _set(conn, space_id, shot=state.shot, shot_sha=state.head)
    elif state.head != space["head_sha"]:
        note(conn, space, f"{command}: {state.what}" if state.what else command)
    _set(conn, space_id, base_sha=state.base if state.files else None, head_sha=state.head if state.files else None, files=json.dumps([f.model_dump() for f in state.files]),
         diff=state.diff, checks=json.dumps(checks))


def _busy(conn, chat_id: str) -> bool:
    return conn.execute("SELECT 1 FROM assistant_messages WHERE chat_id = ? AND status = 'pending'", (chat_id,)).fetchone() is not None


def view(conn, space) -> Workspace:
    files, checks = json.loads(space["files"]), json.loads(space["checks"])
    repo = conn.execute("SELECT name FROM repos WHERE repo_id = ?", (space["repo_id"],)).fetchone()
    log = conn.execute("SELECT at, what FROM assistant_log WHERE workspace_id = ? ORDER BY entry_id DESC LIMIT 100", (space["workspace_id"],)).fetchall()
    return Workspace(**{**dict(space), "files": files,
                        "picture": "" if not space["shot"] else "now" if space["shot_sha"] == (space["head_sha"] or space["shot_sha"]) else "old", "repo": repo["name"] if repo else "a removed repo", "busy": _busy(conn, space["chat_id"]),
                        "checks": {k: {"status": v["status"], "current": v["sha"] == space["head_sha"]} for k, v in checks.items()},
                        "tests_changed": [f["path"] for f in files if not f["added_file"] and _is_test(f["path"])],
                        "log": [Entry(**dict(e)) for e in reversed(log)]})


def _is_test(path: str) -> bool:
    parts = path.lower().split("/")
    return any(p in _TESTS for p in parts) or parts[-1].startswith("test_") or "_test." in parts[-1] or ".test." in parts[-1] or ".spec." in parts[-1]


def of_chat(conn, chat_id: str) -> list[Workspace]:
    rows = conn.execute("SELECT * FROM assistant_workspaces WHERE chat_id = ? AND (head_sha IS NOT NULL OR shot != '' OR status != 'open') ORDER BY created_at", (chat_id,))
    return [view(conn, r) for r in rows.fetchall()]


def finish(conn, workspace_id: str, command: str, head_sha: str | None = None) -> Workspace:
    """The operator pressed Keep or Throw away."""
    space = row(conn, workspace_id)
    if space["status"] != "open" or space["head_sha"] is None:
        raise LeaseError("there is nothing to decide here now")
    if _busy(conn, space["chat_id"]):
        raise LeaseError("the assistant is still at work; stop it or wait for its answer")
    if command == "keep" and head_sha != space["head_sha"]:
        raise LeaseError("the changes are no longer those you saw; look at them again")
    if space["node_id"] not in desk.ready(conn):
        if command == "keep":
            raise LeaseError(f"{space['node_id']} is off, or its compute is off")
        _set(conn, workspace_id, status="dropped", diff="", shot="", reason=f"{space['node_id']} was off, so the branch {space['branch']} is still there")
        note(conn, space, "Thrown away while the PC was off; its branch stays there")
        return view(conn, row(conn, workspace_id))
    title = conn.execute("SELECT title FROM assistant_chats WHERE chat_id = ?", (space["chat_id"],)).fetchone()
    wanted = job(conn, space, command, head=space["head_sha"], title=(title["title"] if title else "")[:80])
    desk.queue(conn, None, command, {"place": repos.row(conn, space["repo_id"])["name"]}, wanted, space["repo_id"], space["node_id"], LEVEL, workspace_id)
    _set(conn, workspace_id, status="keeping" if command == "keep" else "dropping", reason="")
    note(conn, space, f"You pressed {'Keep' if command == 'keep' else 'Throw away'}")
    return view(conn, row(conn, workspace_id))
