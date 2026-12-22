"""Generates schematic replies, only when the operator asked for one.

POST /schematics/{id}/generate stores a pending message; this loop answers it. One reply is
written at a time and it fills a planner slot (limits.py). The saved planner list, or critic
list for a critique, decides the model and is tried from the top. The model sees the chat and
the draft and nothing else: the coordinator has no access to repo files. Its answer is only
text or a new draft version; it cannot freeze, hand off or start anything. An `ollama` entry
is answered by the PC (schematic_local.py); cloud entries need the session's or repo's consent.
"""

import asyncio
import json
import logging
import time

from . import (app_config, hierarchy, limits, prompt_budget, providers, repos,
               runtime_keys, schematic_local, schematic_replies, schematics)
from .errors import LeaseError
from .provider_client import (ProviderBusy, ProviderRateLimited, ProviderRejected,
                              ProviderUnavailable, complete)
from .role_models import LOCAL, dump

log = logging.getLogger(__name__)
POLL_SECONDS = 1.0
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


def _check_entry(conn, session, role: str, choice: dict) -> dict:
    """The entry's route, or ProviderConflict saying why it may not answer this session."""
    if choice["provider_id"] == LOCAL:
        schematic_local.check(conn)
    else:
        _check_privacy(conn, session)
    return hierarchy.check(conn, role, choice)


def _require_usable(conn, session, role: str, choices: list[dict]) -> None:
    reasons = []
    for choice in choices:
        try:
            route = _check_entry(conn, session, role, choice)
            if route["provider_id"] is None or runtime_keys.source(
                    providers.get_row(conn, route["provider_id"])) != "none":
                return
            reasons.append("the provider has no API key")
        except providers.ProviderConflict as exc:
            reasons.append(str(exc))
    raise providers.ProviderConflict(f"no model in the {role} list can be used now: "
                                     + "; ".join(dict.fromkeys(reasons)))


def request(conn, session_id: str, mode: str):
    """Queue one reply. Refused at once if nothing could write it."""
    session = schematics._require(conn, session_id, "open")
    if schematics._pending(conn, session_id):
        raise LeaseError("a reply is already being generated")
    if mode == "critique" and not session.latest_version:
        raise LeaseError("there is no draft to criticise yet")
    role, choices = _models(conn, mode)
    if not choices:
        raise providers.ProviderConflict("no planner model is set: save a planner list with "
                                         "PATCH /config")
    _require_usable(conn, session, role, choices)
    conn.execute("INSERT INTO schematic_messages (session_id, role, mode, status, base_version, "
                 "created_at) VALUES (?, 'assistant', ?, 'pending', ?, ?)",
                 (session_id, mode, session.latest_version, time.time()))
    return schematics.messages(conn, session_id, 1)[0]


def fail_interrupted(conn) -> None:
    """At startup: a restart ends what was being generated here. The PC's work goes on."""
    conn.execute("UPDATE schematic_messages SET status = 'failed', finished_at = ?, "
                 "reason = 'the coordinator restarted' WHERE status = 'pending' "
                 "AND task_id IS NULL", (time.time(),))


def _prompt(conn, message, limit: int, chat_limit: int | None = None) -> str:
    """Raises ProviderConflict, so the next list entry is tried, if the plan does not fit."""
    session = schematics.get(conn, message["session_id"])
    # A plan a model wrote is in the draft already; repeating it would push out real messages.
    chat = "\n\n".join(
        f"{m.role}: " + (f"(wrote plan version {m.draft_version})" if m.draft_version else m.content)
        for m in schematics.messages(
        conn, session.session_id) if m.status == "done" and m.content)
    saved = schematics.draft(conn, session.session_id, message["base_version"])
    plan = json.dumps(saved.draft.model_dump(mode="json", exclude={"parts": {
        "__all__": {"role_models"}}}), separators=(",", ":"), ensure_ascii=False) if saved else "none yet"
    try:
        prompt, dropped = prompt_budget.fit(
            f"{RULES}\n\nTask: {session.title}\n\nCurrent draft: {plan}\n\nConversation:\n",
            chat, f"\n\n{ASK[message['mode']]}", limit, chat_limit)
    except prompt_budget.PromptTooLarge as exc:
        raise providers.ProviderConflict(str(exc)) from None
    # Still pending, so it may change; the last model asked is the one whose value stays.
    conn.execute("UPDATE schematic_messages SET dropped_chars = ? WHERE message_id = ?",
                 (dropped, message["message_id"]))
    return prompt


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
    return dict(message), *_models(conn, message["mode"])


def _open_route(app, conn, message: dict, role: str, choice: dict):
    """Checked again just before the call: settings may have changed since the click."""
    route = _check_entry(conn, schematics.get(conn, message["session_id"]), role, choice)
    row = providers.get_row(conn, route["provider_id"])
    if row["provider_id"] in app.state.limits.skip(conn):
        raise ProviderBusy
    prompt = _prompt(conn, message, prompt_budget.CLOUD_LIMIT, prompt_budget.CLOUD_CHAT)
    return route, runtime_keys.effective(row), prompt, runtime_keys.resolve_key(
        row, app.state.settings.master_key)


def _hand_to_pc(conn, message: dict, role: str, choice: dict, passed: list[dict]) -> None:
    _check_entry(conn, schematics.get(conn, message["session_id"]), role, choice)
    prompt = _prompt(conn, message, prompt_budget.LOCAL_LIMIT)
    schematic_local.queue(conn, message, prompt, choice, passed)


async def _answer(app, message: dict, role: str, choices: list[dict]):
    """The arguments of schematic_replies.finish from the first model that answers, or None
    if the PC was asked: its worker sends the reply later (schematic_local.py)."""
    passed, limiter = schematic_replies.tried(message), app.state.limits
    done = {(f["provider_id"], f["model"]) for f in passed}

    def step(action, *args):
        with app.state.db.transaction() as conn:
            return action(conn, *args)

    for choice in choices:
        if (choice["provider_id"], choice.get("model")) in done:
            continue  # Already failed for this message, before it came back from the PC.
        pid = choice["provider_id"]
        try:
            if pid == LOCAL:
                await asyncio.to_thread(step, _hand_to_pc, message, role, choice, passed)
                return None
            route, row, prompt, key = await asyncio.to_thread(
                step, lambda conn: _open_route(app, conn, message, role, choice))
            reply = await complete(row, route["model"], prompt, key,
                                   app.state.provider_transport,
                                   on_attempt=lambda: limiter.reserve(row))
            limiter.succeeded(pid)
            text = reply.replace(key, "[redacted]")
            reason = schematic_replies.unusable(message["mode"], text, reply.truncated)
            if reason is None:
                return text, "done", "", route, reply.usage, passed
        except ProviderRateLimited as exc:
            limiter.rate_limited(pid, exc.retry_after)
            reason = str(exc)
        except (ProviderUnavailable, ProviderRejected, providers.ProviderConflict,
                providers.MasterKeyError) as exc:
            reason = str(exc)
        passed.append(schematic_replies.fallback(choice, reason))
    reason = passed[-1]["reason"] if passed else "the model list is empty"
    return "", "failed", reason, {}, None, passed


async def run_once(app) -> bool:
    """Work on at most one pending reply. False means there was nothing to do."""
    def step(action, *args):
        with app.state.db.transaction() as conn:
            return action(conn, *args)

    await asyncio.to_thread(step, schematic_local.sweep)
    claimed = await asyncio.to_thread(step, _claim)
    if claimed is None:
        return False
    message = claimed[0]
    try:
        result = await _answer(app, *claimed)
    except Exception as exc:  # Never leave it pending: that would block the session.
        log.error("schematic reply failed (%s)", type(exc).__name__)
        result = ("", "failed", f"internal error: {type(exc).__name__}", {}, None,
                  schematic_replies.tried(message))
    if result is not None:
        await asyncio.to_thread(step, schematic_replies.finish, message, *result)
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
