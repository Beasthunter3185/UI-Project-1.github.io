"""Generates schematic replies with a cloud model, only when the operator asked for one.

POST /schematics/{id}/generate stores a pending message; this loop answers it. One reply is
written at a time and it fills a planner slot (limits.py). The saved planner list, or critic
list for a critique, decides the model and is tried from the top. The model sees the chat and
the draft and nothing else: the coordinator has no access to repo files. Its answer is only
text or a new draft version; it cannot freeze, hand off or start anything.
"""

import asyncio
import json
import logging
import time

from pydantic import ValidationError

from . import (app_config, hierarchy, limits, providers, repos, runtime_keys, schematics,
               usage)
from .errors import LeaseError
from .provider_client import ProviderRateLimited, ProviderRejected, ProviderUnavailable, complete
from .role_models import dump
from .schematic_models import Draft

log = logging.getLogger(__name__)
POLL_SECONDS = 1.0
CONTEXT_LIMIT = 24_000  # Characters of chat; the newest part is kept.
REPLY_LIMIT = 40_000
RULES = ("You help plan a software task before anyone starts it. You cannot see the code or run "
         "anything, so say what you assume instead of inventing file contents.")
ASK = {
    "chat": "Reply to the last message. Be brief and concrete, and ask what you need to know.",
    "critique": ("Argue against the current draft: missing parts, wrong order, unsafe "
                 "assumptions, untestable goals. List the most serious problems first."),
    "draft": (
        "Write the plan as one JSON object and nothing else:\n"
        '{"summary": "...", "parts": [{"id": "lower-case-id", "goal": "...", '
        '"files": ["relative/path.py"], "invariants": ["..."], "risks": ["..."], '
        '"checks": ["pytest"], "depends_on": [], '
        '"roles": ["developer", "tester", "contrarian"]}], "open_questions": ["..."]}\n'
        "1 to 20 parts. checks may only hold: " + ", ".join(app_config.CHECK_NAMES) + ". "
        "depends_on holds ids of other parts, at most one each if the plan is for a repo."),
}


def _models(conn, mode: str) -> tuple[str, list[dict]]:
    """The role and its list. A critique without its own list uses the planner's."""
    saved = dump(app_config.load(conn).role_models)
    role = "critic" if mode == "critique" and saved.get("critic") else "planner"
    return role, saved.get(role, [])


def _check_privacy(conn, session) -> None:
    if session.repo_id and not session.allow_cloud \
            and not repos.row(conn, session.repo_id)["allow_cloud_review"]:
        raise providers.ProviderConflict("this repo does not allow cloud reviewers; the session "
                                         "needs allow_cloud to send its chat to a cloud model")


def request(conn, session_id: str, mode: str):
    """Queue one reply. Refused at once if nothing could write it."""
    session = schematics._require(conn, session_id, "open")
    if schematics._pending(conn, session_id):
        raise LeaseError("a reply is already being generated")
    if mode == "critique" and not session.latest_version:
        raise LeaseError("there is no draft to criticise yet")
    _check_privacy(conn, session)
    role, choices = _models(conn, mode)
    if not choices:
        raise providers.ProviderConflict("no planner model is set: save a planner list with "
                                         "PATCH /config (local planning is not available)")
    if hierarchy.pick(conn, role, choices) is None:
        raise providers.ProviderConflict(f"no model in the {role} list can be used now")
    conn.execute("INSERT INTO schematic_messages (session_id, role, mode, status, base_version, "
                 "created_at) VALUES (?, 'assistant', ?, 'pending', ?, ?)",
                 (session_id, mode, session.latest_version, time.time()))
    return schematics.messages(conn, session_id, 1)[0]


def fail_interrupted(conn) -> None:
    """At startup: a restart ends whatever was being generated."""
    conn.execute("UPDATE schematic_messages SET status = 'failed', finished_at = ?, "
                 "reason = 'the coordinator restarted' WHERE status = 'pending'", (time.time(),))


def _prompt(conn, message) -> str:
    session = schematics.get(conn, message["session_id"])
    chat = "\n\n".join(f"{m.role}: {m.content}" for m in schematics.messages(
        conn, session.session_id) if m.status == "done" and m.content)
    saved = schematics.draft(conn, session.session_id, message["base_version"])
    plan = json.dumps(saved.draft.model_dump(mode="json", exclude={"parts": {
        "__all__": {"role_models"}}}), indent=1) if saved else "none yet"
    return (f"{RULES}\n\nTask: {session.title}\n\nCurrent draft: {plan}\n\n"
            f"Conversation:\n{chat[-CONTEXT_LIMIT:]}\n\n{ASK[message['mode']]}")


def _claim(conn):
    """Take the oldest pending reply if a planner slot is free."""
    pool = limits.pool_usage(conn).get("planner")
    if pool and pool["in_use"] >= pool["cap"]:
        return None
    message = conn.execute("SELECT * FROM schematic_messages WHERE status = 'pending' "
                           "AND started_at IS NULL ORDER BY message_id LIMIT 1").fetchone()
    if message is None:
        return None
    conn.execute("UPDATE schematic_messages SET started_at = ? WHERE message_id = ?",
                 (time.time(), message["message_id"]))
    return dict(message), _prompt(conn, message), *_models(conn, message["mode"])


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


def _finish(conn, message: dict, reply: str, status: str, reason: str, route: dict,
            spent: usage.Usage | None) -> None:
    reply = schematics.scrub(reply)[:REPLY_LIMIT]
    if status == "done" and message["mode"] == "draft":
        try:
            new = _parse(reply)
            old = schematics.draft(conn, message["session_id"], message["base_version"])
            kept = {p.id: p.role_models for p in old.draft.parts} if old else {}
            for part in new.parts:
                part.role_models = kept.get(part.id, {})
            schematics.save_draft(conn, message["session_id"], message["base_version"], new,
                                  "planner")
        except (ValueError, LeaseError) as exc:  # Kept as text; the last draft stays.
            status, reason = "failed", str(exc)
    conn.execute(
        "UPDATE schematic_messages SET status = ?, content = ?, reason = ?, provider_id = ?, "
        "model = ?, input_tokens = ?, output_tokens = ?, finished_at = ? WHERE message_id = ?",
        (status, reply, runtime_keys.snippet(reason, 300), route.get("provider_id"),
         route.get("model"), spent and spent.input_tokens, spent and spent.output_tokens,
         time.time(), message["message_id"]))


def _open_route(app, conn, message: dict, role: str, choice: dict):
    """Checked again just before the call: settings may have changed since the click."""
    _check_privacy(conn, schematics.get(conn, message["session_id"]))
    route = hierarchy.check(conn, role, choice)
    row = providers.get_row(conn, route["provider_id"])
    if row["provider_id"] in app.state.limits.skip(conn):
        raise ProviderUnavailable("provider is at its request limit or cooling down")
    return route, runtime_keys.effective(row), runtime_keys.resolve_key(
        row, app.state.settings.master_key)


async def _answer(app, message: dict, prompt: str, role: str, choices: list[dict]):
    """(reply, status, reason, route, usage) from the first model in the list that answers."""
    reason, route, limiter = "the model list is empty", {}, app.state.limits
    for choice in choices:
        try:
            def open_route():
                with app.state.db.transaction() as conn:
                    return _open_route(app, conn, message, role, choice)
            route, row, key = await asyncio.to_thread(open_route)
            pid = route["provider_id"]
            reply = await complete(row, route["model"], prompt, key,
                                   app.state.provider_transport,
                                   on_attempt=lambda: limiter.record(pid))
            limiter.succeeded(pid)
            text = reply.replace(key, "[redacted]")
            if text.strip() and not (reply.truncated and message["mode"] == "draft"):
                return text, "done", "", route, reply.usage
            reason = "the reply was cut off" if text.strip() else "the reply was empty"
        except ProviderRateLimited as exc:
            limiter.rate_limited(route["provider_id"], exc.retry_after)
            reason = str(exc)
        except (ProviderUnavailable, ProviderRejected, providers.ProviderConflict,
                providers.MasterKeyError) as exc:
            reason = str(exc)
    return "", "failed", reason, route, None


async def run_once(app) -> bool:
    """Answer at most one pending reply. False means there was nothing to do."""
    def step(action, *args):
        with app.state.db.transaction() as conn:
            return action(conn, *args)

    claimed = await asyncio.to_thread(step, _claim)
    if claimed is None:
        return False
    message = claimed[0]
    try:
        result = await _answer(app, *claimed)
    except Exception as exc:  # Never leave it pending: that would block the session.
        log.error("schematic reply failed (%s)", type(exc).__name__)
        result = ("", "failed", f"internal error: {type(exc).__name__}", {}, None)
    await asyncio.to_thread(step, _finish, message, *result)
    return True


async def loop(app) -> None:
    while True:
        try:
            worked = await run_once(app)
        except Exception as exc:
            log.error("schematic planner failed (%s)", type(exc).__name__)
            worked = False
        if not worked:
            await asyncio.sleep(POLL_SECONDS)
