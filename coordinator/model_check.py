"""Tries a cloud model on a few fixed reviews before a run depends on it.

The prompts, the call and the verdict parser are the ones a real review uses. Two short reviews
decide: correct code must pass and a planted bug must be found. Longer ones then measure how much
the model can read and still find a bug. A provider that is busy says nothing about the model, so
such a check stays unfinished and an earlier result stands. Answers are never stored.
"""

import asyncio
import logging
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import model_check_prompts as prompts
from . import providers, runtime_keys
from .errors import LeaseError
from .models import Verdict
from .prompting import NO_VERDICT, judge, verdict_question
from .provider_client import (ProviderBusy, ProviderRateLimited, ProviderRejected, ProviderUnavailable,
                              complete)

log = logging.getLogger(__name__)
LONGEST_WAIT = 90.0  # Seconds. A longer pause means the day's allowance is probably gone.
NOT_TRIED = "longer reviews were not tried"
WAITS = 6            # Pauses for a per-minute limit within one check.


class TryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")


class ModelCheck(BaseModel):
    provider_id: str
    model: str
    status: Literal["passed", "failed", "untested"]
    running: bool = False
    reason: str = ""             # Why it failed, or what limited it.
    unfinished: str = ""         # Why the newest try gave no result. Kept in memory only.
    seconds: float | None = None    # One request, on average.
    max_chars: int | None = None    # The longest prompt it reviewed correctly.
    checked_at: float | None = None


class Unfinished(Exception):
    """The provider could not answer now. The message is safe to show."""


class _Caller:
    """Sends one prompt at a time and waits out the per-minute limits every cloud call obeys."""

    def __init__(self, row, model: str, key: str, limiter, transport):
        self.row, self.model, self.key, self.limiter = row, model, key, limiter
        self.transport, self.times, self.waits = transport, [], 0

    async def _pause(self, until: float) -> None:
        wait, self.waits = until - time.time(), self.waits + 1
        if wait > LONGEST_WAIT or self.waits > WAITS:
            raise Unfinished("the provider is at its limit; try again later")
        await asyncio.sleep(max(wait, 0) + 0.1)

    async def ask(self, prompt: str):
        pid = self.row["provider_id"]
        while True:
            started = time.monotonic()
            try:
                answer = await complete(self.row, self.model, prompt, self.key, self.transport,
                                        on_attempt=lambda: self.limiter.reserve(self.row))
            except ProviderRateLimited as exc:
                until = self.limiter.rate_limited(pid, exc.retry_after)
                if (exc.retry_after or 0) > LONGEST_WAIT:  # The shared cooldown is capped lower.
                    raise Unfinished("the provider is at its limit; try again later") from None
                await self._pause(until)
            except ProviderBusy:
                await self._pause(self.limiter.opens_at(pid))
            else:
                self.limiter.succeeded(pid, answer.usage)
                self.times.append(time.monotonic() - started)
                return answer

    async def verdict(self, prompt: str) -> tuple[Verdict, str]:
        answer = await self.ask(prompt)
        value, reason = judge(answer, True, answer.truncated)
        if reason == NO_VERDICT:  # A real review is asked once for the missing line too.
            value, reason = judge(f"{answer}\n\n{await self.ask(verdict_question(answer))}", True)
        return value, reason


def _no_answer(reason: str) -> bool:
    """judge() also returns FAIL or BLOCK when there was no usable review."""
    return reason == NO_VERDICT or "cut off" in reason or reason.startswith("model ")


async def _short(caller: _Caller) -> str:
    """"" if both short reviews are right, else what went wrong."""
    for case, wanted, wrong in (
            (prompts.GOOD, (Verdict.PASS, Verdict.WARN), "it rejected correct code"),
            (prompts.BUG, (Verdict.FAIL,), "it missed a plain bug")):
        value, reason = await caller.verdict(prompts.review(case))
        if _no_answer(reason):
            return reason
        if value not in wanted:
            return f"{wrong} (it said {value})"
    return ""


async def _longest(caller: _Caller) -> tuple[int, str]:
    """(characters of the longest prompt it reviewed correctly, what limited it)."""
    limited = ""
    for size in prompts.SIZES:
        prompt = prompts.long_review(size)
        try:
            value, reason = await caller.verdict(prompt)
        except (ProviderRejected, ProviderUnavailable) as exc:  # Mostly: too large for this plan.
            too_long = "HTTP 413" in str(exc)
            limited = limited or ("this plan does not take longer texts" if too_long
                                  else f"longer reviews were refused: {exc}")
            continue
        except Unfinished as exc:
            limited = f"{NOT_TRIED}: {exc}"
            break
        if value == Verdict.FAIL and not _no_answer(reason):
            return len(prompt), limited
        limited = limited or ("a longer review got no usable answer" if _no_answer(reason)
                              else "it missed the bug in a longer review")
    return len(prompts.review(prompts.BUG)), limited


async def run(row, model: str, key: str, limiter, transport=None) -> ModelCheck:
    """The result to store. Raises Unfinished if the provider gave no fair chance."""
    caller, reason, chars = _Caller(row, model, key, limiter, transport), "", None
    try:
        reason = await _short(caller)
    except ProviderRejected as exc:  # Retired or unknown model, or it takes no plain text.
        reason = str(exc)
        if any(f"HTTP {code}" in reason for code in (401, 403)):
            raise Unfinished(f"{reason}; check the API key") from None
    except ProviderUnavailable as exc:
        raise Unfinished(str(exc)) from None
    failed = bool(reason)
    if not failed:
        chars, reason = await _longest(caller)
    seconds = round(sum(caller.times) / len(caller.times), 1) if caller.times else None
    return ModelCheck(provider_id=row["provider_id"], model=model, status="failed" if failed else "passed",
                      reason=runtime_keys.snippet(reason.replace(key, "[redacted]"), 300),
                      seconds=seconds, max_chars=chars, checked_at=time.time())


def save(conn, base_url: str, found: ModelCheck) -> None:
    values = {**found.model_dump(exclude={"running", "unfinished"}), "base_url": base_url}
    conn.execute(f"INSERT OR REPLACE INTO model_checks ({', '.join(values)}) "
                 f"VALUES ({', '.join('?' * len(values))})", tuple(values.values()))


def stored(conn) -> dict[tuple[str, str], ModelCheck]:
    """Results that still apply: a provider that moved to another address must be tried again."""
    urls = {r["provider_id"]: runtime_keys.effective(r)["base_url"]
            for r in conn.execute("SELECT * FROM providers")}
    return {(r["provider_id"], r["model"]): ModelCheck(**{k: r[k] for k in r.keys() if k != "base_url"})
            for r in conn.execute("SELECT * FROM model_checks") if urls.get(r["provider_id"]) == r["base_url"]}


def fits(conn, chars: int):
    """A test for list entries: can this one read a review of `chars` characters?

    Only a measured limit says no. The PC checks the size itself, against its own context."""
    limits_ = {key: c.max_chars for key, c in stored(conn).items() if c.status == "passed"
               and c.max_chars < prompts.SIZES[0] and not c.reason.startswith(NOT_TRIED)}

    def check(choice: dict) -> bool:
        row = providers.get_row(conn, choice["provider_id"])
        model = choice.get("model") or (runtime_keys.effective(row)["default_model"] if row else None)
        return chars <= limits_.get((choice["provider_id"], model), chars)
    return check


def warning(conn, role: str, choice: dict, found: dict) -> str:
    """What to say about a reviewer in a saved list, or ""."""
    row = providers.get_row(conn, choice["provider_id"])
    if row is None or role not in ("tester", "contrarian", "critic"):
        return ""
    model = choice.get("model") or runtime_keys.effective(row)["default_model"]
    check = found.get((choice["provider_id"], model))
    if check is None:
        return f"{role}: {row['label']}, {model} has not been tested"
    return f"{role}: {row['label']}, {model} failed its test: {check.reason}" if check.status == "failed" else ""


class Checks:
    """The checks running now and why the last ones did not finish. One per provider at a time."""

    def __init__(self):
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._unfinished: dict[tuple[str, str], str] = {}

    def start(self, app, row, model: str, key: str) -> None:
        if any(pid == row["provider_id"] for pid, _ in self._tasks):
            raise LeaseError("a model of this provider is being tried already")
        ident = (row["provider_id"], model)
        self._unfinished.pop(ident, None)
        self._tasks[ident] = asyncio.create_task(self._work(app, ident, row, key))

    async def _work(self, app, ident, row, key: str) -> None:
        try:
            found = await run(row, ident[1], key, app.state.limits, app.state.provider_transport)

            def keep():
                with app.state.db.transaction() as conn:
                    if providers.get_row(conn, ident[0]) is not None:  # Deleted meanwhile.
                        save(conn, row["base_url"], found)
            await asyncio.to_thread(keep)
        except Unfinished as exc:
            self._unfinished[ident] = runtime_keys.snippet(str(exc).replace(key, "[redacted]"), 300)
        except Exception as exc:
            log.error("model check stopped (%s)", type(exc).__name__)
            self._unfinished[ident] = "the check stopped unexpectedly"
        finally:
            self._tasks.pop(ident, None)

    def view(self, conn) -> list[ModelCheck]:
        found = stored(conn)
        for ident in {**self._tasks, **self._unfinished}:
            found.setdefault(ident, ModelCheck(provider_id=ident[0], model=ident[1], status="untested"))
        return [c.model_copy(update={"running": k in self._tasks, "unfinished": self._unfinished.get(k, "")})
                for k, c in sorted(found.items())]

    def cancel(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
