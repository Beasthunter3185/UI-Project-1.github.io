"""Finishes a pending schematic reply, whoever wrote it: a cloud provider or the PC.

A reply is only text or a new draft version. It cannot freeze, hand off or start anything.
Functions take a connection inside Database.transaction().
"""

import json
import time

from pydantic import ValidationError

from . import runtime_keys, schematics, usage
from .errors import LeaseError
from .schematic_models import Draft

REPLY_LIMIT = 40_000


def tried(message) -> list[dict]:
    """The entries of the model list this reply already moved past, with the reasons."""
    return json.loads(message["fallbacks"])


def fallback(choice: dict, reason: str) -> dict:
    return {"provider_id": choice["provider_id"], "model": choice.get("model"),
            "reason": runtime_keys.snippet(reason, 200)}


def unusable(mode: str, text: str, truncated: bool) -> str | None:
    """Why the next model should be asked instead, or None if the reply can be kept."""
    if not text.strip():
        return "the reply was empty"
    return "the reply was cut off" if truncated and mode == "draft" else None


def _parse(text: str) -> Draft:
    """The draft in a reply. ValueError with a short reason that does not quote the reply."""
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(text[start:end + 1])
        for part in found.get("parts") or []:
            part.pop("role_models", None)  # Models are the operator's choice.
        return Draft(**found)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "plan"
        raise ValueError(f"the plan is not valid ({where}: {first['msg']})") from None
    except (ValueError, TypeError, AttributeError):
        raise ValueError("the reply is not a JSON plan") from None


def finish(conn, message, reply: str, status: str, reason: str, route: dict,
           spent: usage.Usage | None, fallbacks: list[dict]) -> None:
    """route: provider_id, model and, for the PC, node_id of whoever answered."""
    reply = schematics.scrub(reply)[:REPLY_LIMIT]
    if status == "done" and message["mode"] == "draft":
        try:
            new = _parse(reply)
            old = schematics.draft(conn, message["session_id"], message["base_version"])
            kept = {p.id: p.role_models for p in old.draft.parts} if old else {}
            for part in new.parts:
                part.role_models = kept.get(part.id, {})
            schematics.save_draft(conn, message["session_id"], message["base_version"], new,
                                  "planner", message["message_id"])
        except (ValueError, LeaseError) as exc:  # Kept as text; the last draft stays.
            status, reason = "failed", str(exc)
    conn.execute(
        "UPDATE schematic_messages SET status = ?, content = ?, reason = ?, provider_id = ?, "
        "model = ?, node_id = ?, input_tokens = ?, output_tokens = ?, fallbacks = ?, "
        "finished_at = ? WHERE message_id = ?",
        (status, reply, runtime_keys.snippet(reason, 300), route.get("provider_id"),
         route.get("model"), route.get("node_id"), spent and spent.input_tokens,
         spent and spent.output_tokens, json.dumps(fallbacks), time.time(),
         message["message_id"]))
