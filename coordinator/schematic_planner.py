"""Generates schematic replies, only when the operator asked for one.

POST /schematics/{id}/generate stores a pending message; this loop answers it. One reply is
written at a time and it fills a planner slot (limits.py). The saved planner list, or critic
list for a critique, decides the model and is tried from the top. The model sees the chat,
the draft, file names and what it asked to see in the repo (repo_looks.py). Its answer is only
text or a new draft version; it cannot freeze, hand off or start anything. An `ollama` entry
is answered by the PC (schematic_local.py); cloud entries need the session's or repo's consent.
"""

import asyncio
import logging
import time

from . import (app_config, hierarchy, limits, model_options, prompt_budget, providers, repo_looks,
               runtime_keys, schematic_local, schematic_prompt, schematic_replies, schematics, sources)
from .errors import LeaseError
from .provider_client import (ProviderBusy, ProviderRateLimited, ProviderRejected,
                              ProviderUnavailable, complete)
from .role_models import LOCAL, dump

log = logging.getLogger(__name__)
POLL_SECONDS = 1.0


def _models(conn, mode: str) -> tuple[str, list[dict]]:
    """The role and its list. A critique without its own list uses the planner's."""
    saved = dump(app_config.load(conn).role_models)
    role = "critic" if mode == "critique" and saved.get("critic") else "planner"
    return role, saved.get(role, [])


def _check_privacy(conn, session) -> None:
    kept = sources.private(sources.rows(conn, session.session_id))
    if kept:
        raise providers.ProviderConflict(
            f"the repo {', '.join(kept)} does not allow cloud reviewers, and the plan has no "
            "allow_cloud for it, so its chat stays on the PC")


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


def _options(app, conn, message: dict) -> dict:
    """The models this reply may suggest. Only a plan can carry suggestions."""
    if message["mode"] != "draft":
        return {}
    return model_options.build(conn, app.state.model_cache, [
        r["repo_id"] for r in sources.rows(conn, message["session_id"])])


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
    prompt = schematic_prompt.build(conn, message, _options(app, conn, message),
                                    prompt_budget.CLOUD_LIMIT, prompt_budget.CLOUD_CHAT, cloud=True)
    return route, runtime_keys.effective(row), prompt, runtime_keys.resolve_key(
        row, app.state.settings.master_key)


def _hand_to_pc(app, conn, message: dict, role: str, choice: dict, passed: list[dict]) -> None:
    _check_entry(conn, schematics.get(conn, message["session_id"]), role, choice)
    prompt = schematic_prompt.build(conn, message, _options(app, conn, message),
                                    prompt_budget.local_limit(conn))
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
                await asyncio.to_thread(step, lambda conn: _hand_to_pc(
                    app, conn, message, role, choice, passed))
                return None
            route, row, prompt, key = await asyncio.to_thread(
                step, lambda conn: _open_route(app, conn, message, role, choice))
            reply = await complete(row, route["model"], prompt, key,
                                   app.state.provider_transport,
                                   on_attempt=lambda: limiter.reserve(row))
            limiter.succeeded(pid, reply.usage)
            text = reply.replace(key, "[redacted]")
            reason = schematic_replies.unusable(message["mode"], text, reply.truncated)
            if reason is None:
                if await asyncio.to_thread(step, lambda conn: repo_looks.take(
                        conn, message, text, sources.rows(conn, message["session_id"]), True, passed)):
                    return None  # A PC looks into the repo first; then the message comes back here.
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
