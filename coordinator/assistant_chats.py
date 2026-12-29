"""Stores the assistant's chats and says what an answer is waiting for.

Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid

from pydantic import BaseModel, Field

from . import assistant_cards, assistant_lead, assistant_work, db, desk, permits, schematics, workspaces
from .errors import LeaseError, NotFound
from .models import TaskStatus

TITLE = 80


class Fallback(BaseModel):
    provider_id: str
    model: str | None = None
    reason: str


class Look(BaseModel):
    """What was looked up, as the operator sees it: whole, private repos included."""

    command: str
    fields: dict
    text: str


class Point(BaseModel):
    text: str
    done: bool


class Message(BaseModel):
    message_id: int
    role: str
    status: str
    content: str
    reason: str
    lookups: list[Look]
    card: assistant_cards.Card | None = None
    waiting: str = ""  # While pending: for what.
    todo: list[Point] = []
    step: int = 0  # Of assistant_work.STEPS, while it works.
    notes: list[str] = []  # Why a model that thinks ahead was not asked (assistant_lead.py).
    permission: bool = False  # It waits for the operator's yes or no (permits.py).
    provider_id: str | None
    model: str | None
    node_id: str | None
    output_tokens: int | None
    fallbacks: list[Fallback]
    created_at: float


class Chat(BaseModel):
    chat_id: str
    title: str
    created_at: float
    updated_at: float


class ChatDetail(Chat):
    messages: list[Message]


class ChatList(BaseModel):
    chats: list[Chat]
    answers: int    # How often a model answered, and
    malformed: int  # how often it wrote a command that could not be used.


class Say(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    spoken: bool = False


def _row(conn, chat_id: str):
    row = conn.execute("SELECT * FROM assistant_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    if row is None:
        raise NotFound("unknown chat")
    return row


def list_all(conn) -> ChatList:
    rows = conn.execute("SELECT * FROM assistant_chats ORDER BY updated_at DESC LIMIT 200").fetchall()
    count = conn.execute("SELECT COUNT(*), IFNULL(SUM(malformed), 0) FROM assistant_messages "
                         "WHERE role = 'assistant' AND status = 'done'").fetchone()
    return ChatList(chats=[Chat(**dict(r)) for r in rows], answers=count[0], malformed=count[1])


def _waiting(conn, row) -> str:
    if row["status"] != "pending":
        return ""
    if permits.waiting(conn, row["message_id"]):
        return "Waiting for your permission..."
    if not row["task_id"]:
        if assistant_lead.due(conn, row):
            return "Another model improves the plan..."
        return row["reason"] or "Looking things up and writing..."
    task = db.task_row(conn, row["task_id"])
    look = desk.of_task(conn, row["task_id"])
    if look:
        where = json.loads(look["fields"]).get("place", "")
        if look["workspace_id"]:
            does = "runs a check in" if look["command"] == "run_check" else "changes files in a copy of"
            return f"{task['claimed_by']} {does} {where}..." if task["status"] == TaskStatus.LEASED else f"Waiting for {look['node_id']} to go on in {where}..."
        return f"{task['claimed_by']} looks into {where}..." if task["status"] == TaskStatus.LEASED else f"Waiting for a PC to look into {where}..."
    if task["status"] == TaskStatus.LEASED:
        return f"{task['claimed_by']} " + ("improves the plan..." if assistant_lead.due(conn, row) else "is writing...")
    busy = conn.execute("SELECT l.node_id, t.role, r.topic FROM leases l JOIN tasks t USING (task_id) LEFT JOIN runs r "
                        "ON r.run_id = t.run_id WHERE t.status = 'leased' AND t.provider_id IS NULL LIMIT 1").fetchone()
    if busy is None:
        return "Waiting for your PC to pick this up..."
    of = f' of "{busy["topic"]}"' if busy["topic"] else ""
    return f"Waiting: {busy['node_id']} first finishes the {busy['role'] or 'current'} step{of}. A PC does one thing at a time."


def _message(conn, row) -> Message:
    card = json.loads(row["card"]) if row["card"] else None
    looks = [Look(command=x["command"], fields=x["fields"], text="\n".join(line["text"] for line in x["lines"]))
             for x in json.loads(row["lookups"])]
    return Message(**{**dict(row), "lookups": looks, "fallbacks": json.loads(row["fallbacks"]), "waiting": _waiting(conn, row), "todo": json.loads(row["todo"]), "notes": assistant_lead.state(row)["notes"],
                      "step": row["steps"] + 1 if row["status"] == "pending" and assistant_work.working(row, json.loads(row["lookups"])) else 0,
                      "permission": row["status"] == "pending" and permits.waiting(conn, row["message_id"]) is not None,
                      "card": card and assistant_cards.view(conn, card["command"], card["fields"], bool(row["pressed_at"]))})


def detail(conn, chat_id: str) -> ChatDetail:
    rows = conn.execute("SELECT * FROM assistant_messages WHERE chat_id = ? ORDER BY message_id DESC LIMIT 200",
                        (chat_id,)).fetchall()
    return ChatDetail(**dict(_row(conn, chat_id)), messages=[_message(conn, r) for r in reversed(rows)])


def pending(conn, chat_id: str):
    return conn.execute("SELECT * FROM assistant_messages WHERE chat_id = ? AND status = 'pending'", (chat_id,)).fetchone()


def say(conn, chat_id: str | None, content: str, spoken: bool = False) -> str:
    """Store what the operator wrote and queue an answer. Returns the chat's id."""
    text, now = schematics.scrub(content.strip()), time.time()
    if not text:
        raise LeaseError("write something first")
    if chat_id is None:
        chat_id, title = uuid.uuid4().hex, " ".join(text.split())
        db._insert(conn, "assistant_chats", {"chat_id": chat_id, "created_at": now, "updated_at": now,
                                             "title": title if len(title) <= TITLE else title[:TITLE - 3] + "..."})
    _row(conn, chat_id)
    if pending(conn, chat_id):
        raise LeaseError("an answer is still being written")
    conn.execute("UPDATE assistant_chats SET updated_at = ? WHERE chat_id = ?", (now, chat_id))
    db._insert(conn, "assistant_messages", {"chat_id": chat_id, "role": "user", "content": text, "created_at": now, "finished_at": now})
    db._insert(conn, "assistant_messages", {"chat_id": chat_id, "role": "assistant", "status": "pending", "spoken": int(spoken), "created_at": now})
    return chat_id


def press(conn, chat_id: str, message_id: int) -> None:
    """The card's button was used. Only for display: the page already called the normal route."""
    if not conn.execute("UPDATE assistant_messages SET pressed_at = IFNULL(pressed_at, ?) WHERE chat_id = ? AND message_id = ? "
                        "AND card IS NOT NULL", (time.time(), chat_id, message_id)).rowcount:
        raise NotFound("unknown card")


def remove(conn, chat_id: str) -> None:
    _row(conn, chat_id)
    if workspaces.unfinished(conn, chat_id):
        raise LeaseError("this chat has changed files that are neither kept nor thrown away; decide that first")
    conn.execute("UPDATE assistant_workspaces SET shot = '' WHERE chat_id = ? AND shot != ''", (chat_id,))
    conn.execute("DELETE FROM assistant_messages WHERE chat_id = ?", (chat_id,))
    conn.execute("DELETE FROM assistant_chats WHERE chat_id = ?", (chat_id,))
