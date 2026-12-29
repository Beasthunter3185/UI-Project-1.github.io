"""Turns a frozen schematic into runs: one per repo, each waiting for approval in Alerts.

Each repo records its run in the transaction that creates it. If a later one fails, handing off
again makes only the missing runs. Functions take a connection inside Database.transaction().
"""

import time

from . import app_config, db, fanout, project_checks, repo_listing, repos, schematics, sources
from .errors import LeaseError
from .gate_models import CheckSpec, StopHookPolicy
from .loop_schema import LoopSchema
from .models import RunCreate
from .providers import ProviderConflict
from .schematic_models import HandOff, Part

FRESH_SECONDS = 600  # How long a reading of the newest commit counts as current.


def _policy(conn, parts: list[Part], body: HandOff, folder: str) -> StopHookPolicy:
    if body.stop_hook_policy is not None:
        return body.stop_hook_policy
    settings = app_config.load(conn)
    proposed = [n for n in [*app_config.CHECK_NAMES, *project_checks.names(conn, folder)] if any(n in p.checks for p in parts)]
    proposed += sorted({n for p in parts for n in p.checks} - set(proposed))  # No PC offers them any more; creating the run says so.
    names = proposed or project_checks.usual(conn, folder, settings.default_checks)
    if len(names) > project_checks.MOST:
        raise ProviderConflict(f"the parts name {len(names)} different checks, and a run can have {project_checks.MOST}: {', '.join(names)}")
    if not names:
        raise ProviderConflict("no checks: propose some in the plan, save default_checks, "
                               "or send a stop_hook_policy")
    return StopHookPolicy(checks=[CheckSpec(name=n) for n in names])


def _shares(conn, session_id: str) -> tuple:
    session = schematics._require(conn, session_id, "frozen")
    parts = schematics.draft(conn, session_id, session.frozen_version).draft.parts
    return session, sources.groups(parts, sources.rows(conn, session_id))


def _base(conn, session, source, body: HandOff) -> str | None:
    """The newest commit, by its number if a PC read it since the freeze (sources.refresh). An older
    reading is not used: the repo may have moved on. The PC then looks up the branch as it starts."""
    if body.base_ref:
        return body.base_ref
    since = max(session.updated_at, time.time() - FRESH_SECONDS)
    found = repo_listing.names(conn, source["repo_id"], repo_listing.ref_of(source))
    return found["sha"] if found and found["finished_at"] >= since else source["base_ref"]


def requests(conn, session_id: str, body: HandOff) -> list[tuple[str | None, RunCreate]]:
    """[(repo_id or None, run)] still to create. No run has a first task: the plan must be approved."""
    session, shares = _shares(conn, session_id)
    if shares[0][0] is None and (body.base_ref or body.max_rounds or body.stop_hook_policy):
        raise ProviderConflict("base_ref, max_rounds and stop_hook_policy need a repo session")
    if body.base_ref and len(shares) > 1:
        raise ProviderConflict("base_ref fits one repo only; set it on each repo of the plan")
    common = {"auto_fan_out": False, "max_retries": body.max_retries, "role_models": body.role_models,
              "take_turns": body.take_turns}
    wanted = []
    for source, parts in shares:
        if source is None:
            wanted.append((None, RunCreate(topic=session.title, **common)))
        elif source["run_id"] is None:
            suffix = f" ({source['name']})" if len(shares) > 1 else ""
            wanted.append((source["repo_id"], RunCreate(
                topic=session.title[:200 - len(suffix)] + suffix, repo_id=source["repo_id"],
                base_ref=_base(conn, session, source, body), max_rounds=body.max_rounds,
                stop_hook_policy=_policy(conn, parts, body, repos.row(conn, source["repo_id"])["root_path"]), **common)))
    return wanted


def attach(conn, session_id: str, repo_id: str | None, run, master_key: str | None) -> None:
    """In the transaction that creates the run: give it its parts. The last one closes the session."""
    _, shares = _shares(conn, session_id)  # Again: another hand-off may have won.
    source, parts = next((s for s in shares if (s[0] and s[0]["repo_id"]) == repo_id), (None, None))
    if parts is None or (source and source["run_id"]):
        raise LeaseError("this repo's parts were already handed off")
    fanout.submit(conn, run.run_id, LoopSchema(
        run_id=run.run_id, requires_approval=True, sub_loops=[p.sub_loop() for p in parts]), master_key)
    if source:
        conn.execute("UPDATE schematic_sources SET run_id = ? WHERE session_id = ? AND repo_id = ?",
                     (run.run_id, session_id, repo_id))
    if not any(s and s["run_id"] is None and s["repo_id"] != repo_id for s, _ in shares):
        first = next((s["run_id"] for s, _ in shares if s and s["run_id"]), run.run_id)
        schematics._set(conn, session_id, status="handed_off", run_id=first)
    db.add_event(conn, "schematic.handed_off", session_id=session_id, run_id=run.run_id)


def reopen_problem(conn, session) -> str | None:
    """Why the plan cannot be edited again, or None. Work that may still start must be rejected first."""
    runs = [r["run_id"] for r in sources.rows(conn, session.session_id) if r["run_id"]]
    if session.status == "handed_off" and not runs:
        runs = [session.run_id]
    if session.status not in ("frozen", "handed_off"):
        return "only a frozen plan, or one that was rejected, can be reopened"
    if any(fanout.status(conn, run_id) != "rejected" for run_id in runs):
        return "reject every run of this plan in Alerts first, or start a new plan"
    return None
