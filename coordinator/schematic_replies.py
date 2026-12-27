"""Finishes a pending schematic reply, whoever wrote it: a cloud provider or the PC.

A reply is only text or a new draft version. It cannot freeze, hand off or start anything.
Functions take a connection inside Database.transaction().
"""

import json
import time

from pydantic import ValidationError

from . import model_options, repo_looks, runtime_keys, schematics, usage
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


def _questions(found: dict) -> dict:
    """Questions may come with a suggested answer: {"question": "...", "suggested": "..."}."""
    asked = found.get("open_questions") or []
    pairs = [(q.get("question"), q.get("suggested")) if isinstance(q, dict) else (q, None) for q in asked]
    pairs = [(" ".join(q.split()) if isinstance(q, str) else q, a) for q, a in pairs]  # One line each on the page.
    return {**found, "open_questions": [q for q, _ in pairs],
            "suggested_answers": {q: " ".join(str(a).split())[:300] for q, a in pairs if isinstance(q, str) and a}}


def _parse(text: str, options: dict) -> tuple[Draft, dict]:
    """The draft in a reply and the models it suggests per part. ValueError with a short reason that does not quote the reply."""
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(text[start:end + 1])
        # Models are the operator's choice: a reply can only suggest one of the codes it was given.
        wanted = []
        for part in found.get("parts") or []:
            part.pop("role_models", None)
            wanted.append(part.pop("models", None))
        found = _questions(found)
        draft = Draft(**found)
        picked = {p.id: model_options.suggested(models, p.roles, options)
                  for p, models in zip(draft.parts, wanted)}
        return draft, {part: models for part, models in picked.items() if models}
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "plan"
        raise ValueError(f"the plan is not valid ({where}: {first['msg']})") from None
    except (ValueError, TypeError, AttributeError):
        raise ValueError("the reply is not a JSON plan") from None


def finish(conn, message, reply: str, status: str, reason: str, route: dict,
           spent: usage.Usage | None, fallbacks: list[dict]) -> None:
    """route: provider_id, model and, for the PC, node_id of whoever answered."""
    reply, suggestions = schematics.scrub(reply)[:REPLY_LIMIT], None
    if status == "done" and message["mode"] == "draft":
        try:
            asked = conn.execute("SELECT model_options FROM schematic_messages WHERE message_id = ?",
                                 (message["message_id"],)).fetchone()[0]
            new, suggestions = _parse(reply, json.loads(asked or "{}"))
            old = schematics.draft(conn, message["session_id"], message["base_version"])
            kept = {p.id: p for p in old.draft.parts} if old else {}
            for part in new.parts:
                if part.id in kept:
                    part.role_models = kept[part.id].role_models
                    part.source = part.source or kept[part.id].source
            schematics.save_draft(conn, message["session_id"], message["base_version"], new,
                                  "planner", message["message_id"])
        except (ValueError, LeaseError) as exc:  # Kept as text; the last draft stays.
            status, reason, suggestions = "failed", str(exc), None
    conn.execute(
        "UPDATE schematic_messages SET status = ?, content = ?, reason = ?, provider_id = ?, "
        "model = ?, node_id = ?, input_tokens = ?, output_tokens = ?, fallbacks = ?, "
        "suggestions = ?, finished_at = ? WHERE message_id = ?",
        (status, reply, runtime_keys.snippet(reason, 300), route.get("provider_id"),
         route.get("model"), route.get("node_id"), spent and spent.input_tokens,
         spent and spent.output_tokens, json.dumps(fallbacks),
         json.dumps(suggestions) if suggestions else None, time.time(),
         message["message_id"]))
    repo_looks.erase(conn, message["message_id"])
