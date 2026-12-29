"""What the numbers say, in words, and whether they say anything yet. Pure."""

from math import comb
from statistics import median


from .lab import Result

TITLES = {"one": "One model", "tests": "One model, tests first", "crew": "Crew on this PC", "two": "Crew on two PCs"}
SURE = 0.05


class Row(Result):
    setup: str  # Which models and settings; rows of another setup are never mixed in.
    way: str
    task: str
    level: str
    round: int


def chance(better: int, worse: int) -> float:
    """How often pure luck would give a difference at least this large (two-sided sign test)."""
    n, k = better + worse, max(better, worse)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k, n + 1)) / 2**n) if n else 1.0


def versus(rows: list[Row], way: str, base: str = "one") -> tuple[int, int, int]:
    """(tasks compared, better, worse), per task: several rounds of one task are not independent."""
    def score(which: str) -> dict[str, dict[int, bool]]:
        out: dict[str, dict[int, bool]] = {}
        for r in rows:
            if r.way == which:
                out.setdefault(r.task, {})[r.round] = r.outcome == "solved"
        return out
    mine, theirs = score(way), score(base)
    diffs = [sum(mine[t][n] - theirs[t][n] for n in mine[t].keys() & theirs[t].keys())
             for t in mine.keys() & theirs.keys() if mine[t].keys() & theirs[t].keys()]
    return len(diffs), sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)


def verdict(rows: list[Row], way: str) -> str:
    count, better, worse = versus(rows, way)
    if not count:
        return ""
    luck = chance(better, worse)
    head = f"{TITLES[way]} against one model, {count} tasks: better in {better}, worse in {worse}. "
    if luck >= SURE:
        return head + "Too close to call: luck alone could do this. More rounds may settle it."
    return head + (f"{TITLES[way]} is better at these tasks." if better > worse else "One model alone is better at these tasks.")


def render(rows: list[Row]) -> str:
    ways = [w for w in TITLES if any(r.way == w for r in rows)]
    out = ["| | Solved | Finished but wrong | Gave up | Attempts per task | Middle time |", "|---|---|---|---|---|---|"]
    for way in ways:
        mine = [r for r in rows if r.way == way]
        count = {o: sum(r.outcome == o for r in mine) for o in ("solved", "wrong", "stopped")}
        out.append(f"| {TITLES[way]} | {count['solved']} of {len(mine)} | {count['wrong']} | {count['stopped']} | "
                   f"{sum(r.attempts for r in mine) / len(mine):.1f} | {median(r.seconds for r in mine):.0f} s |")
    out += ["", *(text for way in ways if way != "one" and (text := verdict(rows, way))), "",
            "| Task | Level | " + " | ".join(TITLES[w] for w in ways) + " |", "|---|---|" + "---|" * len(ways)]
    for task, level in dict.fromkeys((r.task, r.level) for r in rows):
        cells = [", ".join(f"{r.outcome} ({r.seconds:.0f} s)" + (f": {r.note}" if r.note else "")
                           for r in rows if r.way == w and r.task == task) or "-" for w in ways]
        out.append(f"| {task} | {level} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"
