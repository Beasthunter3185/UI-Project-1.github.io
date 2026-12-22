"""Finds parts of one repo plan that would change the same file side by side. Pure.

Each sub-loop has its own branch and nothing merges them, so two parallel parts can both pass
their checks and still conflict when the operator merges. Parts that depend on each other are
fine: the later one starts from the earlier one's verified commit.
"""

from itertools import combinations


def _ancestors(sub_loops) -> dict[str, set[str]]:
    """Every part a part waits for, directly or not. The graph is known to have no cycle."""
    needs = {s.sub_loop_id: set(s.depends_on) for s in sub_loops}

    def walk(part: str) -> set[str]:
        return needs[part].union(*(walk(p) for p in needs[part]))

    return {part: walk(part) for part in needs}


def _files(sub) -> dict[str, str]:
    # Windows treats names that differ only in case as one file.
    return {path.lower(): path for path in (sub.brief.files if sub.brief else [])}


def conflict(sub_loops) -> str | None:
    """What to fix, or None if no two parallel parts list the same file."""
    before = _ancestors(sub_loops)
    for a, b in combinations(sub_loops, 2):
        first, second = a.sub_loop_id, b.sub_loop_id
        shared = _files(a).keys() & _files(b).keys()
        if shared and first not in before[second] and second not in before[first]:
            names = ", ".join(sorted(_files(a)[path] for path in shared)[:5])
            return (f"parts {first} and {second} run side by side and both change {names}; "
                    "make one depend on the other, or split the files")
    return None


def warnings(sub_loops) -> list[str]:
    return [f"{s.sub_loop_id} has no file list, so it may change any file in the repo"
            for s in sub_loops if not _files(s)]
