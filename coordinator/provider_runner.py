"""Runs cloud tasks on the coordinator, so provider keys never leave this machine.

It takes the same leases, stages, verdicts and artifact path as a worker.
"""

import asyncio
import logging
import time

from . import (handoff_notes, actions, artifacts, db, hierarchy, leases, model_check, outcomes, providers, reports, routing,
               runtime_keys, usage_store)
from .cloud_io import ParentUnavailable, parent_output as _parent_output, store as _store
from .loop_schema import Trigger
from .models import HEARTBEAT_SECONDS, Stage, Verdict
from .prompting import NO_VERDICT, build_prompt, judge, verdict_question
from .provider_client import (ProviderBusy, ProviderRateLimited, ProviderRejected, ProviderUnavailable,
                              complete)
from .routing import CLOUD_NODE

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0
# Releases for an unavailable provider before one counts as a failed attempt.
OUTAGE_ROUNDS = 3
COOLDOWN_SECONDS = 30


def _claim(database, limiter):
    with database.transaction() as conn:
        leases.expire_stale(conn)
        hierarchy.unstick(conn, limiter.cooling(conn))
        # Cooling or full providers and full role pools leave their tasks queued.
        found = routing.next_cloud_task(conn, time.time(), limiter.skip(conn))
        if found is None:
            return None
        # Created once; the leases table needs a node to point at.
        conn.execute("INSERT OR IGNORE INTO nodes (node_id, hardware, compute_enabled, "
                     "last_seen) VALUES (?, '{}', 1, ?)", (CLOUD_NODE, time.time()))
        task, lease = leases.grant(conn, found["task_id"], CLOUD_NODE)
        return task, lease, providers.get_row(conn, task.provider_id)


def _flag_held(conn) -> None:
    """With no key at all nothing is claimed, so flag the runs that are waiting."""
    hierarchy.unstick(conn)  # A list may still name the PC.
    rows = conn.execute(
        "SELECT DISTINCT t.run_id, t.provider_id FROM tasks t JOIN providers p "
        "ON p.provider_id = t.provider_id JOIN runs r ON r.run_id = t.run_id "
        "WHERE t.status = 'queued' AND p.enabled = 1 AND r.removed_at IS NULL").fetchall()
    for row in rows:
        actions.open_item(conn, Trigger.REENTER_KEY, row["run_id"], row["provider_id"],
                          "provider key unavailable; tasks are held")


def _step(database, action, *args):
    with database.transaction() as conn:
        return action(conn, *args)


def _release(conn, lease_id: str, reason: str) -> None:
    lease = conn.execute("SELECT * FROM leases WHERE lease_id = ?", (lease_id,)).fetchone()
    leases.requeue(conn, lease, reason)


def _hold(conn, task_id: str, lease_id: str) -> None:
    """A coordinator setup problem: wait, at no cost to the task."""
    leases.require_running(conn, task_id, CLOUD_NODE, lease_id)
    conn.execute("UPDATE tasks SET not_before = ? WHERE task_id = ?",
                 (time.time() + COOLDOWN_SECONDS, task_id))
    task = leases.get_task(conn, task_id)
    if task.run_id and task.provider_id:
        # Runtime keys live in RAM, so a restart wipes them: ask the operator to re-enter.
        actions.open_item(conn, Trigger.REENTER_KEY, task.run_id, task.provider_id,
                          "provider key unavailable; tasks are held")
    _release(conn, lease_id, "master_key")


def _defer(conn, task_id: str, lease_id: str, reason: str) -> None:
    """Put the task back for later; only repeated outages cost a retry."""
    leases.require_running(conn, task_id, CLOUD_NODE, lease_id)
    rounds = conn.execute("SELECT outages FROM tasks WHERE task_id = ?",
                          (task_id,)).fetchone()[0] + 1
    exhausted = rounds >= OUTAGE_ROUNDS
    conn.execute("UPDATE tasks SET outages = ?, not_before = ? WHERE task_id = ?",
                 (0 if exhausted else rounds, time.time() + COOLDOWN_SECONDS * rounds, task_id))
    if exhausted:
        outcomes.record_verdict(conn, task_id, CLOUD_NODE, lease_id, Verdict.FAIL, reason)
    else:
        _release(conn, lease_id, "provider_unavailable")


def _rate_limited(conn, task_id: str, lease_id: str, until: float) -> None:
    """A 429 or a full window: wait for the provider, at no cost to the task (outages untouched)."""
    leases.require_running(conn, task_id, CLOUD_NODE, lease_id)
    conn.execute("UPDATE tasks SET not_before = ? WHERE task_id = ?", (until, task_id))
    _release(conn, lease_id, "rate_limited")


async def _execute(app, task, lease, provider) -> None:
    database, lease_id = app.state.db, lease.lease_id

    async def advance(stage):
        await asyncio.to_thread(_step, database, leases.advance, task.task_id,
                                CLOUD_NODE, lease_id, stage)

    async def verdict(value, reason, critique=""):
        await asyncio.to_thread(_step, database, outcomes.record_verdict, task.task_id,
                                CLOUD_NODE, lease_id, value, reason, critique)

    async def next_model(reason, wait=True) -> bool:
        """The run's model list may name another model for this role (hierarchy.py)."""
        def move(conn):
            leases.require_running(conn, task.task_id, CLOUD_NODE, lease_id)
            return hierarchy.step(conn, leases.get_task(conn, task.task_id), reason,
                                  app.state.limits.cooling(conn), wait)
        return await asyncio.to_thread(_step, database, move)

    review = task.payload.get("review") is True

    def make_room(conn, chars: int) -> bool:
        """A review longer than this model could read in its test goes to one with room, if any."""
        leases.require_running(conn, task.task_id, CLOUD_NODE, lease_id)
        fits = model_check.fits(conn, chars)
        if fits({"provider_id": task.provider_id, "model": task.model}):
            return False
        reason = f"the review is {chars} characters, more than this model could read in its test"
        if hierarchy.step(conn, leases.get_task(conn, task.task_id), reason,
                          app.state.limits.cooling(conn), fits=fits):
            return True
        db.add_event(conn, "task.long_review", task_id=task.task_id, run_id=task.run_id, reason=reason)
        return False

    def prepare():
        with database.transaction() as conn:
            return handoff_notes.prepare(conn, app.state.runs_root, task)

    try:
        await advance(Stage.ISOLATE)
        work = ""
        if review and task.parent_task_id:
            work = await asyncio.to_thread(_parent_output, app, task)
        sent = (await asyncio.to_thread(prepare)).payload
        prompt = build_prompt(sent["prompt"], sent.get("critique"), review, work)
        if review and await asyncio.to_thread(_step, database, make_room, len(prompt)):
            return
        await advance(Stage.RUN)
        try:  # Re-checked at execution: the policy or the task's model may have changed.
            providers.check_free_only(provider["free_only"], provider["kind"], task.model)
        except providers.ProviderConflict as exc:
            raise ProviderRejected(str(exc)) from None
        # Runtime (in-memory) key first, then the stored one, then the env default.
        key = runtime_keys.resolve_key(provider, app.state.settings.master_key)
        limiter, pid = app.state.limits, provider["provider_id"]
        response = await complete(runtime_keys.effective(provider), task.model, prompt, key,
                                  app.state.provider_transport,
                                  on_attempt=lambda: limiter.reserve(provider))
        limiter.succeeded(pid, response.usage)
        await asyncio.to_thread(usage_store.record_safe, database, task, CLOUD_NODE, response.usage)
        # The key works again: clear any "re-enter key" request for this provider.
        await asyncio.to_thread(_step, database, actions.resolve_where, Trigger.REENTER_KEY,
                                None, provider["provider_id"])
        # A provider or prompt could make the model repeat the key; never keep it.
        truncated, response = response.truncated, response.replace(key, "[redacted]")
        await _store(app, task, lease_id, prompt, response)
        value, reason = judge(response, review, truncated)
        if reason == NO_VERDICT:  # Ask once for the missing line before giving up on this model.
            line = await complete(runtime_keys.effective(provider), task.model,
                                  verdict_question(response), key, app.state.provider_transport,
                                  on_attempt=lambda: limiter.reserve(provider))
            limiter.succeeded(pid, line.usage)
            response = f"{response}\n\n{line.replace(key, '[redacted]')}"
            await _store(app, task, lease_id, prompt, response)
            value, reason = judge(response, review)
        # An empty answer, or a review cut off before its verdict, says nothing about the work:
        # another model may answer, and otherwise the same task is tried again.
        unusable = (not response.strip() or reason == NO_VERDICT
                    or (value == Verdict.FAIL and "cut off" in reason))
        if unusable and await next_model(reason):
            return
        await advance(Stage.GOVERN)
        rejected = value in (Verdict.FAIL, Verdict.BLOCK)
        await verdict(value, reason, response[:8000] if review and rejected and not unusable else "")
        if not rejected:
            await advance(Stage.TRACE)
            await advance(Stage.REACH)
    except providers.MasterKeyError as exc:
        log.error("task %s: held (%s)", task.task_id, exc)
        if not await next_model("provider key unavailable"):
            await asyncio.to_thread(_step, database, _hold, task.task_id, lease_id)
    except ProviderRateLimited as exc:
        until = app.state.limits.rate_limited(provider["provider_id"], exc.retry_after)
        log.warning("task %s: rate limited, provider paused", task.task_id)
        if not await next_model("rate limited (HTTP 429)", wait=False):
            await asyncio.to_thread(_step, database, _rate_limited, task.task_id, lease_id, until)
    except ProviderBusy:  # Another caller took the last slot after this task was claimed.
        await asyncio.to_thread(_step, database, _rate_limited, task.task_id, lease_id,
                                app.state.limits.opens_at(provider["provider_id"]))
    except ProviderUnavailable as exc:
        if not isinstance(exc, ParentUnavailable) and await next_model(str(exc), wait=False):
            return
        log.warning("task %s: deferred (%s)", task.task_id, exc)
        await asyncio.to_thread(_step, database, _defer, task.task_id, lease_id, str(exc))
    except (ProviderRejected, artifacts.TooLarge) as exc:
        # ProviderRejected may carry an already-sanitized upstream snippet (HTTP 400/404/422).
        reason = runtime_keys.snippet(str(exc), 300)
        if isinstance(exc, ProviderRejected) and await next_model(reason):
            return
        log.warning("task %s: blocked (%s)", task.task_id, reason)
        await verdict(Verdict.BLOCK, reason)
    except leases.LeaseError:
        raise
    except Exception as exc:
        # Bounded like an outage, so a persistent fault cannot keep calling the provider.
        log.error("task %s: runner error (%s)", task.task_id, type(exc).__name__)
        await asyncio.to_thread(_step, database, _defer, task.task_id, lease_id,
                                f"runner error: {type(exc).__name__}")


async def _renew(database, lease_id: str) -> None:
    """Heartbeat like a worker; returns once the lease is gone."""
    active = [lease_id]
    while lease_id in active:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        _, active = await asyncio.to_thread(
            _step, database, leases.heartbeat, CLOUD_NODE, [lease_id])


async def run_once(app) -> bool:
    """Run at most one cloud task. False means there was nothing to do."""
    if not app.state.settings.master_key and not runtime_keys.any_keys():
        if time.monotonic() - getattr(app.state, "key_flagged_at", -60) >= 30:
            app.state.key_flagged_at = time.monotonic()
            await asyncio.to_thread(_step, app.state.db, _flag_held)
        return False  # No key can be read, so leave cloud tasks queued.
    claimed = await asyncio.to_thread(_claim, app.state.db, app.state.limits)
    if claimed is None:
        return False
    task, lease, _ = claimed
    work = asyncio.create_task(_execute(app, *claimed))
    renew = asyncio.create_task(_renew(app.state.db, lease.lease_id))
    try:
        await asyncio.wait([work, renew], return_when=asyncio.FIRST_COMPLETED)
    finally:
        for pending in (work, renew):
            pending.cancel()
        results = await asyncio.gather(work, renew, return_exceptions=True)
        for error in results:
            if isinstance(error, leases.LeaseError):
                log.warning("task %s: stopped (%s)", task.task_id, error)
            elif isinstance(error, Exception):
                # Only a failure in handling a failure gets here; the lease lapses.
                log.error("task %s: runner error (%s)", task.task_id, type(error).__name__)
        await asyncio.to_thread(reports.flush, app.state.db, app.state.runs_root)
    return True


async def loop(app) -> None:
    while True:
        try:
            worked = await run_once(app)
        except Exception as exc:
            log.error("cloud runner failed (%s)", type(exc).__name__)
            worked = False
        if not worked:
            await asyncio.sleep(POLL_SECONDS)
