"""Answers the assistant's chat, one step at a time.

A step: ask the first usable model of the `assistant` list (else the planner's list). Its answer is
text, a looking command, a change to files (permits.py), or a card. Ordinary code (assistant_commands.py) decides which; a look is
run and the message goes back in line for the next step, within the limits of assistant_work.py. A PC entry becomes a
`planner` task without a run, like a plan reply (schematic_local.py), so workers need no change.
Cloud answers do not use the planner slot. Nothing here changes a run, a plan, a PC or a setting.
"""

import asyncio
import json
import logging
import time

from . import (app_config, assistant_chats, assistant_commands, assistant_lead, assistant_looks, assistant_prompt, assistant_work, desk, hierarchy, leases, node_load, permits, providers,
               runtime_keys, schematic_local, schematic_replies, schematics)
from .assistant_commands import Malformed
from .db import add_event
from .errors import LeaseError
from .models import NODE_ONLINE_TTL_SECONDS, Stage, Task, TaskStatus, Verdict
from .provider_client import ProviderBusy, ProviderRateLimited, ProviderRejected, ProviderUnavailable, complete
from .role_models import LOCAL, dump

log = logging.getLogger(__name__)
POLL_SECONDS, ANSWER_LIMIT = 0.5, 20_000
WAIT_MOST = 300  # Seconds one step may wait for a provider's limit, in all.
NO_ANSWER = "I looked these things up, but the model gave no answer. What it found is below."


def _models(conn) -> tuple[str, list[dict]]:
    saved = dump(app_config.load(conn).role_models)
    role = "assistant" if saved.get("assistant") else "planner"
    return role, saved.get(role, [])


def _check_entry(conn, role: str, choice: dict) -> dict:
    if choice["provider_id"] == LOCAL:
        schematic_local.check(conn)
    route = hierarchy.check(conn, role, choice)
    if route["provider_id"] and runtime_keys.source(providers.get_row(conn, route["provider_id"])) == "none":
        raise providers.ProviderConflict("the provider has no API key")
    return route


def require_model(conn) -> None:
    """Refuse a message at once if nothing could answer it, saying why."""
    role, choices = _models(conn)
    if not choices:
        raise providers.ProviderConflict("no model is set for the assistant: add one under Settings, Models")
    reasons = []
    for choice in choices:
        try:
            _check_entry(conn, role, choice)
            return
        except providers.ProviderConflict as exc:
            reasons.append(str(exc))
    raise providers.ProviderConflict("no model of the assistant can be used now: " + "; ".join(dict.fromkeys(reasons)))


def _finish(conn, message, status: str, content: str, reason: str = "", route: dict | None = None, spent=None, **more) -> None:
    route = route or {}
    values = {"status": status, "content": schematics.scrub(content)[:ANSWER_LIMIT], "reason": runtime_keys.snippet(reason, 300),
              "provider_id": route.get("provider_id"), "model": route.get("model"), "node_id": route.get("node_id"),
              "input_tokens": spent and spent.input_tokens, "output_tokens": spent and spent.output_tokens,
              "finished_at": time.time(), "task_id": None,
              "lookups": json.dumps(desk.shortened(json.loads(message["lookups"]))), **more}
    conn.execute(f"UPDATE assistant_messages SET {', '.join(f'{k} = ?' for k in values)} WHERE message_id = ? "
                 "AND status = 'pending'", (*values.values(), message["message_id"]))


def _again(conn, message, looks: list, malformed: int = 0) -> None:
    conn.execute("UPDATE assistant_messages SET lookups = ?, malformed = malformed + ?, steps = steps + 1, started_at = NULL, task_id = NULL "
                 "WHERE message_id = ?", (json.dumps(looks), malformed, message["message_id"]))
    assistant_lead.notice(conn, message, looks)


def take(conn, app, message, text: str, route: dict, spent, seen: set) -> None:
    """What a model wrote: a look, a change, a card or the answer."""
    looks, limit = json.loads(message["lookups"]), assistant_work.limit(conn, message, json.loads(message["lookups"]))

    def end(content: str, **more) -> None:
        _finish(conn, message, "done", content, route=route, spent=spent, repos=json.dumps(sorted(seen)), **more)

    def told(command: str, fields: dict, words: str, malformed: int = 0) -> None:
        note = {"command": command, "fields": fields, "about": None, "lines": [assistant_looks.Line(text=words).model_dump()]}
        _again(conn, message, [*looks, note], malformed)

    no_answer = f"I stopped because {limit}, and the model gave no answer. What it did and found is below." if limit else NO_ANSWER
    try:
        said, name, fields = assistant_commands.find(text)
    except Malformed as exc:
        return end(no_answer) if limit else told("?", {}, f"That command could not be used: {exc}", 1)
    if point := fields.pop("done", None):
        conn.execute("UPDATE assistant_messages SET todo = ? WHERE message_id = ?", (assistant_work.tick(message, point), message["message_id"]))
    if name is None:
        return end(f"{said}\n\n(I stopped because {limit}.)" if limit and assistant_work.working(message, looks) else said)
    if limit and name not in assistant_commands.CARDS:
        return end(said or no_answer)
    if name in assistant_commands.TODO:
        conn.execute("UPDATE assistant_messages SET todo = ? WHERE message_id = ?", (assistant_work.make(message, fields["points"]), message["message_id"]))
        assistant_lead.want(conn, message, assistant_lead.FIRST)
        return _again(conn, message, looks)
    if name in assistant_commands.LOOKS:
        return _look(conn, app, message, looks, name, fields, lambda: end(said or NO_ANSWER))
    if name in assistant_commands.WORKS:
        found = permits.start(conn, app, message, name, fields)
        if found is None:
            return None  # The operator is asked, or a PC does it; then the message goes on (answered, looked).
        look = {"command": name, "fields": permits.short(name, fields), **found.model_dump(), "ok": False}
        return _again(conn, message, [*looks, look])
    if off := _off(conn, name, fields):  # A button that cannot be pressed helps nobody: the model hears why and answers in words.
        return end(f"{said}\n\n{off}".strip()) if limit else told(
            name, {}, f"This card is not shown, because it cannot be used now: {off} Answer in words instead.")
    return end(said, card=json.dumps({"command": name, "fields": schematics.scrub(_pinned(conn, name, fields))}))


def _look(conn, app, message, looks: list, name: str, fields: dict, give_up) -> None:
    changed = max((i for i, x in enumerate(looks) if x["command"] in assistant_commands.WORKS), default=-1)
    current = looks[changed + 1:] if name in desk.KINDS else looks  # A file may be read again once something changed.
    same = next((x for x in current if x["command"] == name and x["fields"] == fields), None)
    if name in desk.KINDS and not same:
        found = desk.start(conn, app, message, name, fields)
        if found is None:
            return None  # A PC looks; then the message comes back here (looked).
    else:
        found = assistant_looks.run(conn, app, name, fields) if name not in desk.KINDS else None
    same = same or next((x for x in current if x["command"] == name and x["lines"] == found.model_dump()["lines"]), None)
    if same:  # A small model may ask for the same thing until its rounds are used up. One reminder is enough.
        if looks[-1].get("again"):
            return give_up()
        return _again(conn, message, [*(x for x in looks if x is not same), {**same, "again": True}])
    return _again(conn, message, [*looks, {"command": name, "fields": fields, **found.model_dump()}])


def _off(conn, name: str, fields: dict) -> str:
    from .assistant_cards import view
    return view(conn, name, fields, False).off


def _pinned(conn, name: str, fields: dict) -> dict:
    from .assistant_cards import pin
    return pin(conn, name, fields)


# --- on the PC ------------------------------------------------------------------

def _of_task(conn, task_id: str):
    """The message a PC's model is answering. Not one that waits for a look (desk.py)."""
    return None if desk.of_task(conn, task_id) else _waiting_for(conn, task_id)


def _waiting_for(conn, task_id: str):
    return conn.execute("SELECT * FROM assistant_messages WHERE task_id = ? AND status = 'pending'", (task_id,)).fetchone()


def looked(conn, task_id: str, node_id: str, lease_id: str, results: str, state=None) -> Task:
    """A PC did what the model asked for; the model goes on with it."""
    message, look = _waiting_for(conn, task_id), desk.finish(conn, task_id, node_id, lease_id, results, state)
    if message is not None:
        _again(conn, message, [*json.loads(message["lookups"]), look])
    return leases.get_task(conn, task_id)


def _not_looked(conn, task: Task, reason: str) -> bool:
    message, look = _waiting_for(conn, task.task_id), desk.give_up(conn, task, reason)
    if look and message is not None:
        _again(conn, message, [*json.loads(message["lookups"]), look])
    return look is not None


def _go_on(conn, message_id: int, look: dict) -> None:
    message = conn.execute("SELECT * FROM assistant_messages WHERE message_id = ? AND status = 'pending'", (message_id,)).fetchone()
    if message is not None:
        _again(conn, message, [*json.loads(message["lookups"]), look])


def answered(conn, permit_id: str, said: str) -> None:
    """The operator allowed something, or did not."""
    message_id, look = permits.answer(conn, permit_id, said)
    if look:
        _go_on(conn, message_id, look)


def halt(conn, chat_id: str) -> bool:
    """End what is going on in a chat. Whatever a PC does for it ends too."""
    message = assistant_chats.pending(conn, chat_id)
    if message is None:
        return False
    permits.withdraw(conn, message["message_id"])
    if message["task_id"]:
        task = leases.get_task(conn, message["task_id"])
        if desk.give_up(conn, task, "stopped by the operator") is None and task.status in (TaskStatus.QUEUED, TaskStatus.LEASED):
            leases.finish(conn, task.task_id, TaskStatus.FAILED)
    _finish(conn, message, "done", "Stopped.")
    return True


def is_reply(conn, task: Task | None) -> bool:
    return task is not None and _of_task(conn, task.task_id) is not None


def _keep_tried(conn, message, role: str, passed: list[dict]) -> None:
    """The models passed over so far. The one that thinks ahead has a list of its own."""
    if role == assistant_lead.ROLE:
        assistant_lead.passed_over(conn, message, passed)
    else:
        conn.execute("UPDATE assistant_messages SET fallbacks = ? WHERE message_id = ?", (json.dumps(passed), message["message_id"]))


def _prompt(conn, message, role: str, cloud: bool) -> tuple[str, set[str]]:
    return (assistant_lead if role == assistant_lead.ROLE else assistant_prompt).build(conn, message, cloud)


def _planned(conn, message, text: str, by: str, about: set[str]) -> bool:
    """What the model that thinks ahead wrote. False: it was no plan."""
    look = assistant_lead.take(conn, message, text, by, about)
    if look:
        _again(conn, message, [*json.loads(message["lookups"]), look])
    return look is not None


def _hand_to_pc(conn, message, role: str, choice: dict, passed: list[dict]) -> None:
    _check_entry(conn, role, choice)
    prompt, seen = _prompt(conn, message, role, cloud=False)
    payload = {"prompt": prompt, **({"model": choice["model"]} if choice.get("model") else {})}
    task = leases.create_task(conn, "assistant answer", payload, role=schematic_local.ROLE, preferred_backend=LOCAL)
    _keep_tried(conn, message, role, passed)
    conn.execute("UPDATE assistant_messages SET task_id = ?, repos = ? WHERE message_id = ?",
                 (task.task_id, json.dumps(sorted(seen | set(json.loads(message["repos"])))), message["message_id"]))


def _give_up(conn, message, task: Task, reason: str) -> None:
    if task.status in (TaskStatus.QUEUED, TaskStatus.LEASED):
        leases.finish(conn, task.task_id, TaskStatus.FAILED)
        add_event(conn, "task.failed", task_id=task.task_id, reason=reason[:200])
    lead = assistant_lead.state(message)["due"]
    before = assistant_lead.tried(message) if lead else schematic_replies.tried(message)
    _keep_tried(conn, message, assistant_lead.ROLE if lead else "",
                [*before, schematic_replies.fallback({"provider_id": LOCAL, "model": task.payload.get("model")}, reason)])
    conn.execute("UPDATE assistant_messages SET task_id = NULL, started_at = NULL WHERE message_id = ?", (message["message_id"],))


def failed(conn, task: Task, reason: str) -> bool:
    if _not_looked(conn, task, reason or "the PC gave no reason"):
        return True
    message = _of_task(conn, task.task_id)
    if message is not None:
        _give_up(conn, message, task, reason or "the PC could not run the model")
    return message is not None


def reply(conn, app, task_id: str, node_id: str, lease_id: str, text: str, model: str, truncated: bool) -> Task:
    leases.require_running(conn, task_id, node_id, lease_id)
    task, message = leases.get_task(conn, task_id), _of_task(conn, task_id)
    if message is None:
        raise LeaseError("this task does not answer a chat")
    if not text.strip():
        _give_up(conn, message, task, "the reply was empty")
        return leases.get_task(conn, task_id)
    if assistant_lead.state(message)["due"]:
        if not _planned(conn, message, text, f"{node_id}, {model}", set(json.loads(message["repos"]))):
            _give_up(conn, message, task, "it wrote no plan")
            return leases.get_task(conn, task_id)
    else:
        take(conn, app, message, text, {"provider_id": LOCAL, "model": model, "node_id": node_id},
             schematic_local._spent(conn, task), set(json.loads(message["repos"])))
    conn.execute("UPDATE tasks SET stage = ?, verdict = ? WHERE task_id = ?", (Stage.REACH, Verdict.PASS, task_id))
    leases.finish(conn, task_id, TaskStatus.DONE)
    return leases.get_task(conn, task_id)


def _sweep(conn) -> None:
    """Move on from answers and looks the PC will not deliver."""
    for message_id, look in permits.expired(conn):
        _go_on(conn, message_id, look)
    for task, reason in desk.overdue(conn):
        _not_looked(conn, task, reason)
    for message in conn.execute("SELECT * FROM assistant_messages WHERE status = 'pending' AND task_id IS NOT NULL").fetchall():
        if desk.of_task(conn, message["task_id"]):
            continue  # A step on a PC, which needs no role. desk.overdue has looked at it.
        task = leases.get_task(conn, message["task_id"])
        if task.status in (TaskStatus.DONE, TaskStatus.FAILED):
            _give_up(conn, message, task, "the worker sent no answer; it may need an update")
        elif task.status == TaskStatus.QUEUED and (reason := _no_pc(conn)):
            _give_up(conn, message, task, reason)


def _no_pc(conn) -> str:
    """Why no PC's model will answer now. Empty: one can."""
    rows = conn.execute("SELECT n.node_id, n.load FROM nodes n JOIN node_roles r USING (node_id) WHERE n.compute_enabled = 1 AND n.last_seen > ? "
                        "AND r.role = ? AND r.approved = 1", (time.time() - NODE_ONLINE_TTL_SECONDS, schematic_local.ROLE)).fetchall()
    loads = {r["node_id"]: node_load.read(r["load"]) for r in rows}
    if not loads:
        return "the PC went offline or was switched off"
    held = [f"{node}: {load.waiting}" for node, load in loads.items() if load and load.waiting]
    return "; ".join(held) if len(held) == len(loads) else ""


# --- the loop ---------------------------------------------------------------------

def fail_interrupted(conn) -> None:
    conn.execute("UPDATE assistant_messages SET status = 'failed', finished_at = ?, reason = 'the coordinator restarted' "
                 "WHERE status = 'pending' AND task_id IS NULL AND started_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM assistant_permits p "
                 "WHERE p.message_id = assistant_messages.message_id AND p.answer IS NULL)", (time.time(),))


def _claim(conn, waits: dict | None = None):
    _sweep(conn)
    later = [number for number, (until, _) in (waits or {}).items() if until > time.time()]
    message = conn.execute("SELECT * FROM assistant_messages WHERE status = 'pending' AND started_at IS NULL "
                           "AND message_id NOT IN (SELECT value FROM json_each(?)) ORDER BY steps, message_id LIMIT 1",
                           (json.dumps(later),)).fetchone()  # A new question need not wait for long work.
    if message is None:
        return None
    conn.execute("UPDATE assistant_messages SET started_at = ?, reason = '' WHERE message_id = ?", (time.time(), message["message_id"]))
    if assistant_lead.due(conn, message):
        return dict(message), assistant_lead.ROLE, assistant_lead.choices(conn)
    assistant_lead.done(conn, message)  # Out of steps: it has to answer now, not plan.
    role, choices = _models(conn)
    # A question about a private repo goes to a PC first, wherever the PC stands in the list.
    if any(assistant_prompt.hides(conn, [x["about"]] if x["about"] else [], True) for x in json.loads(message["lookups"])):
        choices = sorted(choices, key=lambda c: c["provider_id"] != LOCAL)
    return dict(message), role, choices


def _open(app, conn, message, role: str, choice: dict):
    route = _check_entry(conn, role, choice)
    row = providers.get_row(conn, route["provider_id"])
    if row["provider_id"] in app.state.limits.skip(conn):
        raise ProviderBusy
    prompt, seen = _prompt(conn, message, role, cloud=True)
    route["label"] = row["label"]
    return route, runtime_keys.effective(row), prompt, seen, runtime_keys.resolve_key(row, app.state.settings.master_key)


def _wait(conn, app, message, limited: set[str], passed: list[dict]) -> bool:
    """Every model that is left is at its limit. Long work is worth a short wait; then the same step is tried again."""
    now, limiter = time.time(), app.state.limits
    opens = min(max(limiter.opens_at(pid), limiter.day.opens_at(providers.get_row(conn, pid), now) or 0, now + 1) for pid in limited)
    since = app.state.assistant_waits.get(message["message_id"], (0, now))[1]
    if opens - since > WAIT_MOST:
        return False
    app.state.assistant_waits[message["message_id"]] = (opens, since)
    words = f"Waiting about {max(5, round(opens - now))} seconds: the cloud model is at its limit for now..."
    conn.execute("UPDATE assistant_messages SET started_at = NULL, reason = ?, fallbacks = ? WHERE message_id = ? AND status = 'pending'",
                 (words, json.dumps([p for p in passed if p["provider_id"] not in limited]), message["message_id"]))
    return True


async def _step(app, message: dict, role: str, choices: list[dict]) -> None:
    def tx(action, *args, **kwargs):
        with app.state.db.transaction() as conn:
            return action(conn, *args, **kwargs)

    lead, limiter = role == assistant_lead.ROLE, app.state.limits
    passed = assistant_lead.tried(message) if lead else schematic_replies.tried(message)
    done, limited = {(f["provider_id"], f["model"]) for f in passed}, set()
    for choice in choices:
        if (choice["provider_id"], choice.get("model")) in done:
            continue
        pid = choice["provider_id"]
        try:
            if pid == LOCAL:
                await asyncio.to_thread(tx, _hand_to_pc, message, role, choice, passed)
                return
            route, row, prompt, seen, key = await asyncio.to_thread(tx, lambda conn: _open(app, conn, message, role, choice))
            answer = await complete(row, route["model"], prompt, key, app.state.provider_transport,
                                    on_attempt=lambda: limiter.reserve(row))
            limiter.succeeded(pid, answer.usage)
            text = answer.replace(key, "[redacted]")
            if lead and await asyncio.to_thread(tx, _planned, message, text, f"{route['label']}, {route['model']}", seen):
                return
            if text.strip() and not lead:
                await asyncio.to_thread(tx, _keep_tried, message, role, passed)
                app.state.assistant_waits.pop(message["message_id"], None)
                await asyncio.to_thread(tx, lambda conn: take(conn, app, message, text, route, answer.usage, seen))
                return
            reason = "it wrote no plan" if text.strip() else "the reply was empty"
        except ProviderRateLimited as exc:
            limiter.rate_limited(pid, exc.retry_after)
            limited.add(pid)
            reason = str(exc)
        except ProviderBusy as exc:
            limited.add(pid)
            reason = str(exc) or "at its limit for now"
        except (ProviderUnavailable, ProviderRejected, providers.ProviderConflict, providers.MasterKeyError) as exc:
            reason = str(exc)
        passed.append(schematic_replies.fallback(choice, reason))
    if lead:  # Help is welcome, never needed.
        await asyncio.to_thread(tx, assistant_lead.alone, message, passed)
        return
    if limited and await asyncio.to_thread(tx, _wait, app, message, limited, passed):
        return
    app.state.assistant_waits.pop(message["message_id"], None)
    await asyncio.to_thread(tx, _finish, message, "failed", "", passed[-1]["reason"] if passed else "no model is set for the assistant",
                            fallbacks=json.dumps(passed))


async def run_once(app) -> bool:
    """One step of one waiting answer. False: nothing to do."""
    def tx(action, *args):
        with app.state.db.transaction() as conn:
            return action(conn, *args)

    claimed = await asyncio.to_thread(tx, _claim, app.state.assistant_waits)
    if claimed is None:
        return False
    try:
        await _step(app, *claimed)
    except Exception as exc:  # Never leave it pending: that would block the chat.
        log.error("assistant answer failed (%s)", type(exc).__name__)
        await asyncio.to_thread(tx, _finish, claimed[0], "failed", "", f"internal error: {type(exc).__name__}")
    return True


async def loop(app) -> None:
    while True:
        try:
            worked = await run_once(app)
        except Exception as exc:
            log.error("assistant failed (%s)", type(exc).__name__)
            worked = False
        if not worked:
            await asyncio.sleep(POLL_SECONDS)
