"""What each cloud provider was asked for in the last 24 hours, against the operator's limits.

Counted in memory where every request takes its slot (limits.ProviderLimits), and written to
provider_hours by the sweep, so a restart forgets a few seconds at most. This is a counter of its
own: token_usage stays out of routing. Free plans reset at different times, so a day is the last
24 hours, counted in whole hours and never less.
"""

import threading
import time

from .role_models import LOCAL

HOURS = 25  # The current, unfinished hour and the 24 before it.
LIMITS = ("daily_requests", "daily_tokens")
# Only to spread work between providers without a limit of their own. Never refuses anything.
ASSUMED_REQUESTS = {"gemini": 250, "groq": 100, "openrouter": 50, "openai_compat": 1000}


def _caps(row) -> tuple[int | None, int | None]:
    return tuple(row[name] if name in row.keys() else None for name in LIMITS)


class Allowance:
    def __init__(self):
        self._lock = threading.Lock()
        self._hours: dict[str, dict[int, list[int]]] = {}  # provider -> hour -> [requests, tokens]
        self._changed: set[tuple[str, int]] = set()

    def load(self, conn) -> None:
        with self._lock:
            for r in conn.execute("SELECT * FROM provider_hours"):
                self._hours.setdefault(r["provider_id"], {})[r["hour"]] = [r["requests"], r["tokens"]]

    def add(self, provider_id: str, requests: int = 0, tokens: int = 0, now: float | None = None) -> None:
        hour = int((now if now is not None else time.time()) // 3600)
        with self._lock:
            count = self._hours.setdefault(provider_id, {}).setdefault(hour, [0, 0])
            count[0] += requests
            count[1] += tokens
            self._changed.add((provider_id, hour))

    def used(self, provider_id: str, now: float | None = None) -> tuple[int, int]:
        first = int((now if now is not None else time.time()) // 3600) - HOURS + 1
        with self._lock:
            found = [c for hour, c in self._hours.get(provider_id, {}).items() if hour >= first]
        return sum(c[0] for c in found), sum(c[1] for c in found)

    def opens_at(self, row, now: float | None = None) -> float | None:
        """None while there is something left, else when enough of it has run out."""
        now = now if now is not None else time.time()
        opens = None
        for which, cap in enumerate(_caps(row)):
            left = self.used(row["provider_id"], now)[which]
            if not cap or left < cap:
                continue
            with self._lock:
                hours = sorted(self._hours[row["provider_id"]].items())
            for hour, count in hours:
                if hour <= int(now // 3600) - HOURS:
                    continue
                left -= count[which]
                if left < cap:
                    opens = max(opens or 0, (hour + HOURS) * 3600.0)
                    break
        return opens

    def flush(self, conn) -> None:
        with self._lock:
            rows = [(pid, hour, *self._hours[pid][hour]) for pid, hour in self._changed]
            self._changed.clear()
            old = int(time.time() // 3600) - 2 * HOURS
            for hours in self._hours.values():
                for hour in [h for h in hours if h < old]:
                    del hours[hour]
        for row in rows:  # A provider deleted meanwhile has no row to count for.
            conn.execute("INSERT INTO provider_hours (provider_id, hour, requests, tokens) "
                         "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM providers WHERE provider_id = ?) "
                         "ON CONFLICT(provider_id, hour) DO UPDATE SET requests = excluded.requests, "
                         "tokens = excluded.tokens", (*row, row[0]))
        conn.execute("DELETE FROM provider_hours WHERE hour < ?", (old,))


def spread(conn, choices: list[dict]) -> list[dict]:
    """The entries of a list, the one with the largest share of its day left first; the PC last.

    Tasks that wait for or run on a provider count as requests, so two runs that start together
    do not both pick the same one."""
    first = int(time.time() // 3600) - HOURS + 1
    used = {r["provider_id"]: (r["r"], r["t"]) for r in conn.execute(
        "SELECT provider_id, SUM(requests) AS r, SUM(tokens) AS t FROM provider_hours WHERE hour >= ? "
        "GROUP BY provider_id", (first,))}
    coming = dict(conn.execute("SELECT provider_id, COUNT(*) FROM tasks WHERE provider_id IS NOT NULL "
                               "AND status IN ('queued', 'leased') GROUP BY provider_id").fetchall())
    rows = {r["provider_id"]: r for r in conn.execute("SELECT * FROM providers")}

    def taken(choice: dict) -> float:
        row = rows.get(choice["provider_id"])
        if choice["provider_id"] == LOCAL or row is None:
            return float("inf")
        requests, tokens = used.get(row["provider_id"], (0, 0))
        by_requests, by_tokens = _caps(row)
        share = (requests + coming.get(row["provider_id"], 0)) / (by_requests or ASSUMED_REQUESTS[row["kind"]])
        return max(share, tokens / by_tokens if by_tokens else 0)
    return sorted(choices, key=taken)  # Stable: equal shares keep the operator's order.
