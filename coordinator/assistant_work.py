"""How long the assistant may go on with one message, and its to-do list.

A question gets a few looks. Once it changes files or has made a to-do list it works in steps, until it answers, the
operator presses Stop, or a limit here is reached. Then it has to say how far it came. Code counts and keeps the list; a
model only names its points and says when one is done.
"""

import json
import time

from .assistant_commands import WORKS

LOOKS = 6                # Steps of a message that only looks.
STEPS, MINUTES = 25, 15  # Steps of one that works. Time spent waiting for your answers does not count.
FAILS = 3                # Failed checks in a row, or refused changes in a row.
RECENT = 4               # Results a working model still sees whole.


def working(message, looks: list[dict]) -> bool:
    return bool(json.loads(message["todo"])) or any(x["command"] in WORKS for x in looks)


def _failed_checks(looks) -> int:
    count = 0
    for look in reversed(looks):
        if look["command"] == "advice":  # Help came (assistant_lead.py), so it may try again.
            break
        if look["command"] == "run_check" and "ok" in look:
            if look["ok"]:
                break
            count += 1
    return count


def _refused(looks) -> int:
    count = 0
    for look in reversed(looks):
        if look["command"] in WORKS and look["command"] != "run_check" and "ok" in look:
            if look["ok"]:
                break
            count += 1
    return count


def _minutes(conn, message) -> float:
    asked = conn.execute("SELECT IFNULL(SUM(IFNULL(answered_at, ?) - created_at), 0) FROM assistant_permits WHERE message_id = ?",
                         (time.time(), message["message_id"])).fetchone()[0]
    return (time.time() - message["created_at"] - asked) / 60


def limit(conn, message, looks: list[dict]) -> str:
    """Why it must answer now, in words for the operator. Empty: it may go on."""
    if not working(message, looks):
        return f"it looked {LOOKS} times" if message["steps"] >= LOOKS else ""
    if message["steps"] >= STEPS:
        return f"it used its {STEPS} steps"
    if _minutes(conn, message) >= MINUTES:
        return f"it worked for {MINUTES} minutes"
    if _failed_checks(looks) >= FAILS:
        return f"a check failed {FAILS} times in a row"
    if _refused(looks) >= FAILS:
        return f"{FAILS} changes in a row were not made"
    return ""


def make(message, points: list[str]) -> str:
    """The new list. What was done stays ticked."""
    done = {p["text"] for p in json.loads(message["todo"]) if p["done"]}
    return json.dumps([{"text": text, "done": text in done} for text in points])


def tick(message, number: int) -> str:
    points = json.loads(message["todo"])
    if 1 <= number <= len(points):
        points[number - 1]["done"] = True
    return json.dumps(points)


def listed(message) -> str:
    """For the prompt."""
    return "\n".join(f"{i}. [{'x' if p['done'] else ' '}] {p['text']}" for i, p in enumerate(json.loads(message["todo"]), 1))
