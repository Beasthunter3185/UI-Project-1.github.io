"""Shared pool caps and per-provider request limits. Imports only allowance.py (the day's limits).

Pools: a capped role (planner, contrarian) is claimable only while fewer than `cap` leases
are live on that role, across every run and every node, local or cloud. The count comes from
the `leases` table inside the claim transaction, so two claimers cannot take the last slot.

Providers: an in-memory sliding one-minute request window (rpm) plus a cooldown after a
429. State is lost on restart, which is fine for cooldowns this short. A cooling or full
provider is skipped as a whole, so one 429 pauses every queued task of that provider instead
of each one probing it in turn. Nothing here ever moves a task to another provider;
only a model list the operator wrote can (hierarchy.py).

A schematic reply being generated (schematic_planner.py) fills a planner slot like a lease does.
One that was handed to the PC counts through its lease instead.
"""

import threading
import time
from collections import deque

from .allowance import Allowance

POOL_ROLES = ("planner", "contrarian")
POOL_CAPS: dict[str, int] = {}  # role -> max live leases. Set by configure().
WINDOW_SECONDS = 60.0
COOLDOWN_BASE = 30.0       # First 429 without Retry-After; doubles per consecutive 429.
COOLDOWN_CAP = 900.0       # Never wait longer than 15 minutes on one signal.
DEFAULT_RPM = {"gemini": 10, "groq": 30, "openrouter": 20, "openai_compat": 30}


def configure(planner: int = 1, contrarian: int = 2) -> None:
    POOL_CAPS.clear()
    POOL_CAPS.update({"planner": max(1, int(planner)), "contrarian": max(1, int(contrarian))})


def _in_use_sql(role: str) -> str:
    """Slots of a role's pool in use. `role` is one of POOL_ROLES, never input."""
    leased = ("(SELECT COUNT(*) FROM leases l JOIN tasks lt ON lt.task_id = l.task_id "
              f"WHERE lt.role = '{role}' AND lt.status = 'leased')")
    if role != "planner":
        return leased
    return (f"({leased} + (SELECT COUNT(*) FROM schematic_messages "
            "WHERE status = 'pending' AND started_at IS NOT NULL AND task_id IS NULL))")


def pool_full_sql(alias: str = "t") -> str:
    """SQL true for a task whose role's pool has no free slot. Roles and caps are internal."""
    parts = [f"({alias}.role = '{role}' AND {_in_use_sql(role)} >= {int(cap)})"
             for role, cap in POOL_CAPS.items() if role in POOL_ROLES]
    return "(" + " OR ".join(parts) + ")" if parts else "(0)"


def pool_usage(conn) -> dict:
    return {role: {"cap": cap, "in_use": conn.execute(
        f"SELECT {_in_use_sql(role)}").fetchone()[0]}
        for role, cap in POOL_CAPS.items()}


def rpm_of(row) -> int:
    return row["rpm"] or DEFAULT_RPM.get(row["kind"], 20)


class ProviderLimits:
    def __init__(self):
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}
        self.day = Allowance()

    def _entry(self, provider_id: str) -> dict:
        return self._state.setdefault(
            provider_id, {"calls": deque(), "until": 0.0, "streak": 0, "day": 0.0})

    def _trim(self, entry: dict, now: float) -> None:
        while entry["calls"] and entry["calls"][0] <= now - WINDOW_SECONDS:
            entry["calls"].popleft()

    def reserve(self, row, now: float | None = None) -> bool:
        """Take a slot for one HTTP attempt, retries included. False: none is free now.

        Checking and counting are one step, so two callers cannot both take the last slot.
        """
        now = now if now is not None else time.time()
        with self._lock:
            entry = self._entry(row["provider_id"])
            self._trim(entry, now)
            entry["day"] = self.day.opens_at(row, now) or 0.0
            if entry["day"] or entry["until"] > now or len(entry["calls"]) >= rpm_of(row):
                return False
            entry["calls"].append(now)
            self.day.add(row["provider_id"], requests=1, now=now)
            return True

    def opens_at(self, provider_id: str) -> float:
        """When the next slot could be free."""
        with self._lock:
            entry = self._entry(provider_id)
            return max(entry["until"], entry["day"], entry["calls"][0] + WINDOW_SECONDS if entry["calls"] else 0)

    def rate_limited(self, provider_id: str, retry_after: float | None,
                     now: float | None = None) -> float:
        """A 429: start or extend the cooldown and return when the provider may be used."""
        now = now if now is not None else time.time()
        with self._lock:
            entry = self._entry(provider_id)
            entry["streak"] += 1
            wait = retry_after if retry_after else COOLDOWN_BASE * 2 ** (entry["streak"] - 1)
            entry["until"] = max(entry["until"], now + min(wait, COOLDOWN_CAP))
            return entry["until"]

    def succeeded(self, provider_id: str, usage=None) -> None:
        """usage: usage.Usage of the answer, or None if the provider did not report it."""
        if usage is not None:
            self.day.add(provider_id, tokens=(usage.input_tokens or 0) + (usage.output_tokens or 0))
        with self._lock:
            entry = self._entry(provider_id)
            entry["streak"], entry["until"] = 0, 0.0

    def forget(self, provider_id: str) -> None:
        with self._lock:
            self._state.pop(provider_id, None)

    def skip(self, conn, now: float | None = None) -> list[str]:
        """Providers that must not be called now: cooling down, at their rpm or out of their day."""
        now = now if now is not None else time.time()
        with self._lock:
            out = []
            for row in conn.execute("SELECT * FROM providers"):
                if self.day.opens_at(row, now):
                    out.append(row["provider_id"])
                    continue
                entry = self._state.get(row["provider_id"])
                if entry is None:
                    continue
                self._trim(entry, now)
                if entry["until"] > now or len(entry["calls"]) >= rpm_of(row):
                    out.append(row["provider_id"])
            return out

    def cooling(self, conn, now: float | None = None) -> set[str]:
        """Providers in a 429 cooldown or out of their day. Being at the rpm limit does not count."""
        now = now if now is not None else time.time()
        spent = {r["provider_id"] for r in conn.execute("SELECT * FROM providers") if self.day.opens_at(r, now)}
        with self._lock:
            return spent | {pid for pid, entry in self._state.items() if entry["until"] > now}

    def snapshot(self, conn, now: float | None = None) -> list[dict]:
        now = now if now is not None else time.time()
        with self._lock:
            rows = []
            for row in conn.execute("SELECT * FROM providers ORDER BY created_at"):
                entry = self._entry(row["provider_id"])
                self._trim(entry, now)
                requests, tokens = self.day.used(row["provider_id"], now)
                rows.append({"provider_id": row["provider_id"], "label": row["label"],
                             "kind": row["kind"], "rpm": rpm_of(row),
                             "requests_in_window": len(entry["calls"]),
                             "cooldown_until": entry["until"] if entry["until"] > now else None,
                             "consecutive_429": entry["streak"],
                             "day_requests": requests, "day_tokens": tokens,
                             "daily_requests": row["daily_requests"], "daily_tokens": row["daily_tokens"],
                             "day_opens_at": self.day.opens_at(row, now)})
            return rows
