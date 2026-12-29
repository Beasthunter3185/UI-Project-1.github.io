"""The assistant's questions for permission. A window in the dashboard shows them (docs/assistant.md).

What the window says is written here, from checked fields and never from the model's words. What is done after a yes is
exactly the stored request. An answer needs the operator's passkey (dashboard/signin.py), and speech is never an
answer. Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

from . import db, desk, project_checks, repos, workspaces
from .assistant_commands import WORKS
from .assistant_looks import Found, Line
from .assistant_looks import NotFound as NothingThere
from .errors import LeaseError, NotFound
from .gate_models import PROJECT, RUNS_CODE
from .requests import DeskJob

EXPIRE_SECONDS = 600
KINDS = {"write_file": "change", "change_file": "change", "delete_file": "change", "rename_file": "change", "run_check": "check", "try_app": "app"}
_JOB = {"write_file": "write", "change_file": "change", "delete_file": "delete", "rename_file": "rename", "run_check": "check", "try_app": "try"}
NO = "The operator did not allow this. Do not try it again; ask in words what they would like instead."
EXPIRED = "The operator did not answer within 10 minutes, so nothing was done. Say in words what you wanted to do."


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Literal["once", "chat", "no"]


class Permit(BaseModel):
    permit_id: str
    chat_id: str
    title: str
    lines: list[str]
    text: str       # The new file, or what is replaced by what.
    for_chat: str   # What "Allow for this chat" would mean.
    expires_at: float


def short(command: str, fields: dict) -> dict:
    """The fields without a file's contents, for lists and prompts."""
    return {k: v for k, v in fields.items() if k not in ("text", "old", "new")}


def start(conn, app, message, command: str, fields: dict) -> Found | None:
    """Do it if this is already allowed, else ask. Something to tell the model instead, if it cannot be done."""
    try:
        space = workspaces.find(conn, app, message["chat_id"], fields["place"], app_needed=command == "try_app")
        if command == "run_check":
            _known(conn, space, fields["check"])
    except NothingThere as exc:
        return Found(lines=[Line(text=f"Not possible: {exc}.")])
    more = {k: v for k, v in fields.items() if k in ("path", "to", "text", "old", "check", "steps", "phone")}
    if command == "change_file":
        more["text"] = fields["new"]
    wanted, kind = workspaces.job(conn, space, _JOB[command], **more), KINDS[command]
    if conn.execute("SELECT 1 FROM assistant_permits WHERE workspace_id = ? AND kind = ? AND answer = 'chat'", (space["workspace_id"], kind)).fetchone():
        _go(conn, message, command, short(command, fields), wanted, space)
        return None
    db._insert(conn, "assistant_permits", {"permit_id": uuid.uuid4().hex, "chat_id": message["chat_id"], "message_id": message["message_id"],
                                           "workspace_id": space["workspace_id"], "kind": kind, "command": command, "fields": json.dumps(short(command, fields)),
                                           "request": wanted.model_dump_json(), "created_at": time.time()})
    # Not in line for a model, and no longer waiting for the PC that wrote this.
    conn.execute("UPDATE assistant_messages SET started_at = ?, task_id = NULL WHERE message_id = ?", (time.time(), message["message_id"]))
    workspaces.note(conn, space, f"Asked: {_does(command, fields)}")
    return None


def _known(conn, space, check: str) -> None:
    """Asked before the operator is, so that they never allow something that cannot run."""
    said = project_checks.offers(conn, repos.row(conn, space["repo_id"])["root_path"]).get(space["node_id"])
    own = ", ".join(said.checks) if said else ""
    if check.startswith(PROJECT) and check not in (said.checks if said else []):
        raise NothingThere(f"{space['node_id']} has no check {check} for this repo" + (f"; it has {own}" if own else ""))
    if said and said.apart and check in RUNS_CODE:
        raise NothingThere(f"the code of this repo runs only in a separate Linux box; use {own or 'one of its own checks, once its owner has installed it'}")


def _go(conn, message, command: str, fields: dict, wanted: DeskJob, space) -> None:
    desk.queue(conn, message, command, fields, wanted, space["repo_id"], space["node_id"], workspaces.LEVEL, space["workspace_id"])


def waiting(conn, message_id: int):
    """The open question of a message."""
    return conn.execute("SELECT * FROM assistant_permits WHERE message_id = ? AND answer IS NULL", (message_id,)).fetchone()


def _does(command: str, fields: dict) -> str:
    return {"write_file": "write {path}", "change_file": "change {path}", "delete_file": "delete {path}", "rename_file": "rename {path} to {to}",
            "run_check": "run the check {check}", "try_app": "start the app of {place} and look at it"}[command].format(**fields)


def _view(conn, permit) -> Permit:
    fields, wanted = json.loads(permit["fields"]), DeskJob.model_validate_json(permit["request"])
    space = workspaces.row(conn, permit["workspace_id"])
    name = repos.row(conn, space["repo_id"])["name"]
    lines = [f"PC: {space['node_id']}", f"In a copy of {name}, on its own branch. Your folder stays as it is until you press Keep."]
    if permit["kind"] == "change":
        lines.append(f"Files it changed there so far: {len(json.loads(space['files']))}")
        for_chat = f"It may write, change, rename and delete files in this copy of {name} without asking again."
    elif permit["kind"] == "app":
        lines += ["It uses the command you wrote in Agent Worker on that PC, opens only this app in a hidden browser, and ends it again.",
                  "This runs the project's code, also what the model just wrote, with your Windows account. The copy is no wall against that."]
        for_chat = f"It may start the app of {name} and click through it without asking again."
    else:
        said = project_checks.offers(conn, repos.row(conn, space["repo_id"])["root_path"]).get(space["node_id"])
        lines.append("This runs the project's code, also what the model just wrote, in the separate Linux box of that PC, away from your files." if said and said.apart else
                     "This runs the project's code, also what the model just wrote, with your Windows account. The copy is no wall against that.")
        for_chat = f"It may run the fixed checks (pytest, ruff, node-check, svg-build) and the project's own checks in this copy of {name} without asking again."
    text = f"Replace:\n{wanted.old}\n\nWith:\n{wanted.text}" if permit["command"] == "change_file" else "\n".join(wanted.steps) or wanted.text
    return Permit(permit_id=permit["permit_id"], chat_id=permit["chat_id"], title=f"May the assistant {_does(permit['command'], fields)}?", lines=lines,
                  text=text, for_chat=for_chat, expires_at=permit["created_at"] + EXPIRE_SECONDS)


def pending(conn) -> list[Permit]:
    rows = conn.execute("SELECT * FROM assistant_permits WHERE answer IS NULL AND created_at > ? ORDER BY created_at", (time.time() - EXPIRE_SECONDS,))
    return [_view(conn, r) for r in rows.fetchall()]


def _close(conn, permit, answer: str) -> None:
    conn.execute("UPDATE assistant_permits SET answer = ?, answered_at = ? WHERE permit_id = ?", (answer, time.time(), permit["permit_id"]))
    said = {"once": "You allowed it once", "chat": f"You allowed it for this chat ({permit['kind']})", "no": "You said no", "expired": "Nobody answered"}[answer]
    workspaces.note(conn, workspaces.row(conn, permit["workspace_id"]), said)


def refusal(conn, permit, text: str) -> dict:
    """The look that tells the model that it may not."""
    about = workspaces.row(conn, permit["workspace_id"])["repo_id"]
    return {"command": permit["command"], "fields": json.loads(permit["fields"]), "about": about, "lines": [Line(text=text, repo=about).model_dump()], "ok": False}


def answer(conn, permit_id: str, said: str) -> tuple[int, dict | None]:
    """(the message that goes on, what the model is told). None: the PC does it now."""
    permit = conn.execute("SELECT * FROM assistant_permits WHERE permit_id = ?", (permit_id,)).fetchone()
    if permit is None:
        raise NotFound("unknown question")
    if permit["answer"] or permit["created_at"] < time.time() - EXPIRE_SECONDS:
        raise LeaseError("this question is no longer open")
    space = workspaces.row(conn, permit["workspace_id"])
    _close(conn, permit, said)
    if said == "no":
        return permit["message_id"], refusal(conn, permit, NO)
    if space["status"] != "open":
        return permit["message_id"], refusal(conn, permit, "The workspace was closed in the meantime.")
    message = conn.execute("SELECT * FROM assistant_messages WHERE message_id = ? AND status = 'pending'", (permit["message_id"],)).fetchone()
    if message is None:
        raise LeaseError("the assistant no longer waits for this")
    _go(conn, message, permit["command"], json.loads(permit["fields"]), DeskJob.model_validate_json(permit["request"]), space)
    return permit["message_id"], None


def expired(conn) -> list[tuple[int, dict]]:
    out = []
    for permit in conn.execute("SELECT * FROM assistant_permits WHERE answer IS NULL AND created_at < ?", (time.time() - EXPIRE_SECONDS,)).fetchall():
        _close(conn, permit, "expired")
        out.append((permit["message_id"], refusal(conn, permit, EXPIRED)))
    return out


def withdraw(conn, message_id: int) -> None:
    """The message ended another way (stopped, or its chat was deleted)."""
    if permit := waiting(conn, message_id):
        _close(conn, permit, "no")


assert set(KINDS) == set(_JOB) == set(WORKS)
