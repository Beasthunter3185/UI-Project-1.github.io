"""The "before it starts" list of a repo run: plain facts, each with a level and what to do.

Built from what the coordinator already knows plus the worker's baseline report (baseline.py)
and, for a public GitHub repo, GitHub's newest commit (github_ref.py). It changes nothing and
never blocks anything: it only says what is worth knowing before the attempts are spent.
"""

import re
import time
from typing import Literal

from pydantic import BaseModel

from . import baseline, closing_report, db, enroll, github_ref
from .entities import NODE_ONLINE_TTL_SECONDS

Level = Literal["ok", "warn", "fail", "info"]
_SHA = re.compile(r"[0-9a-f]{7,40}")


class PreflightItem(BaseModel):
    id: str
    level: Level
    title: str
    detail: str = ""
    names: list[str] = []  # Test ids that already fail, so the dashboard can compare them later.


def facts(conn, run_id: str) -> dict | None:
    """What the list is built from. None for a run that changes no repo."""
    run = db.run_row(conn, run_id)
    if run is None or run["repo_id"] is None:
        return None
    repo = conn.execute("SELECT * FROM repos WHERE repo_id = ?", (run["repo_id"],)).fetchone()
    node = run["repo_node_id"] and conn.execute(
        "SELECT * FROM nodes WHERE node_id = ?", (run["repo_node_id"],)).fetchone()
    ready = conn.execute(
        "SELECT 1 FROM nodes n JOIN node_roles r ON r.node_id = n.node_id WHERE n.last_seen > ? "
        "AND n.compute_enabled = 1 AND r.role = 'developer' AND r.approved = 1 LIMIT 1",
        (time.time() - NODE_ONLINE_TTL_SECONDS,)).fetchone()
    started = conn.execute("SELECT base_sha FROM tasks WHERE run_id = ? AND base_sha IS NOT NULL LIMIT 1",
                           (run_id,)).fetchone()
    return {"run": dict(run), "repo": dict(repo), "node": node and dict(node), "removed": bool(node) and node["node_id"] in enroll.hidden(conn), "ready": ready is not None,
            "base": started and started["base_sha"], "baseline": baseline.read(conn, run_id),
            "mended": closing_report.passing(conn, closing_report.final_work(conn, run_id)) if run["status"] == "completed" else set()}


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def _branch(f: dict) -> str | None:
    """The branch the run starts from. None when the run is pinned to one commit."""
    ref = f["run"]["base_ref"] or f["repo"]["default_branch"]
    return None if _SHA.fullmatch(ref) else ref


def _pc(f: dict) -> PreflightItem:
    folder, node = f["repo"]["root_path"], f["node"]
    if node is None:
        if not f["ready"]:
            return PreflightItem(id="pc", level="fail", title="No PC is ready to take this run",
                                 detail="Turn compute on for a PC that has the developer role approved.")
        return PreflightItem(id="pc", level="info", title=f"Waiting for a PC that has the folder {folder}",
                             detail="A repo run goes to a PC whose repos folder contains it, and stays there.")
    if f.get("removed"):
        return PreflightItem(id="pc", level="fail", title=f"{node['node_id']} was removed",
                             detail="This run's branches are on that PC. Restore it under Nodes and pair it again, or remove this run.")
    if node["last_seen"] < time.time() - NODE_ONLINE_TTL_SECONDS:
        return PreflightItem(id="pc", level="fail", title=f"{node['node_id']} is offline",
                             detail="This run stays on the PC that started it. Open the worker on that PC.")
    return PreflightItem(id="pc", level="ok", title=f"{node['node_id']} holds the folder {folder}")


def _start(f: dict) -> PreflightItem:
    report = f["baseline"]
    if report is None:
        known = f["base"]
        return PreflightItem(id="start", level="info",
                             title=f"Starts from {known[:7]}" if known else "Starting commit not known yet",
                             detail="The PC reports the commit and the test results when it starts.")
    when = f", {ago(time.time() - report['committed_at'])}" if report["committed_at"] else ""
    subject = f" “{report['subject']}”" if report["subject"] else ""
    return PreflightItem(id="start", level="ok", title=f"Starts from {report['base_sha'][:7]}{subject}{when}")


def _tests(f: dict) -> list[PreflightItem]:
    out = []
    for check in (f["baseline"] or {}).get("checks", []):
        name = check["name"]
        if check["status"] == "passed":
            out.append(PreflightItem(id=f"tests:{name}", level="ok", title=f"{name} passes on the starting commit"))
        elif name in f.get("mended", ()):  # The run is over: a warning would send the reader after a solved problem.
            out.append(PreflightItem(id=f"tests:{name}", level="ok", title=f"{name} failed on the starting commit and passes now"
                                     + (f": {', '.join(check['failing'][:5])}" if check["failing"] else "")))
        elif check["failing"]:
            many = len(check["failing"])
            out.append(PreflightItem(
                id=f"tests:{name}", level="warn",
                title=f"{many} {'test already fails' if many == 1 else 'tests already fail'} before any change: "
                      + ", ".join(check["failing"][:5]) + ("…" if many > 5 else ""),
                names=check["failing"],
                detail="Unless this task is meant to fix them, the run cannot pass. "
                       "Fix them in the repo first, then make a new run."))
        else:
            out.append(PreflightItem(
                id=f"tests:{name}", level="warn", title=f"{name} did not pass on the starting commit ({check['status']})",
                detail=check["summary"]))
    return out


def _github(f: dict, latest) -> PreflightItem | None:
    parsed, branch = github_ref.owner_and_name(f["repo"]["url"]), _branch(f)
    if f["repo"]["url"] is None:
        return PreflightItem(id="github", level="info", title="No GitHub address is saved for this repo",
                             detail="So the starting commit cannot be compared with GitHub.")
    if parsed is None or branch is None:
        return None  # Another host, or a run pinned to one commit on purpose.
    base = (f["baseline"] or {}).get("base_sha") or f["base"]
    if base is None:
        return None
    newest = latest(*parsed, branch)
    if newest is None:
        return PreflightItem(id="github", level="info", title="Could not compare with GitHub",
                             detail="It may be private, or GitHub did not answer.")
    if newest == base:
        return PreflightItem(id="github", level="ok", title=f"Matches GitHub's {branch} ({newest[:7]})")
    return PreflightItem(
        id="github", level="warn", title=f"GitHub's {branch} is {newest[:7]}, this run starts from {base[:7]}",
        detail=f"If GitHub changed after your PC last pulled, run git pull in {f['repo']['root_path']}, then "
               "remove this run and make a new one. Or your PC has commits that are not pushed yet.")


def items(f: dict | None, latest=None) -> list[PreflightItem]:
    """`latest` looks up GitHub; it is passed in so that no database lock is held meanwhile."""
    if f is None:
        return []
    found = [_pc(f), _start(f), *_tests(f), _github(f, latest or github_ref.latest)]
    return [i for i in found if i is not None]
