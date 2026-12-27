"""Fix finished work: a new run that starts where a finished one ended.

It gets the old goal, the last review, the operator's words and the same models. For a repo it starts from the finished
commit, on the PC that has it, with the same checks. The finished run is never changed.
Functions take a connection inside Database.transaction().
"""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from . import closing_report, combine, db, handoff_notes, hierarchy, removal
from .errors import LeaseError, NotFound
from .gate_models import StopHookPolicy
from .models import RunCreate
from .role_models import LOCAL

MAX_RESULT, MAX_REVIEW = 8_000, 2_000
ALREADY = ("If what is described as wrong turns out to be right already, the correct work is one new test file that proves it, "
           "and nothing else.")


class FixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)  # What is wrong, in the operator's words.
    chain_reviews: bool | None = None  # None: as in the run it corrects.


def problem(conn, run) -> str:
    """Why this run cannot be fixed this way, or ""."""
    if run["removed_at"] is not None:
        return "This run was removed. Restore it first."
    if run["status"] != "completed":
        return "Only a finished run can be fixed. A stopped one is unblocked instead."
    work = closing_report.final_work(conn, run["run_id"])
    if not work:
        return "This run has no finished work."
    if run["repo_id"] and len(work) > 1:
        return "The parts of this run are on separate branches, so there is no one result to start from."
    return ""


def _review(conn, root: Path, run_id: str) -> str:
    """The newest review of the final work, for what it warned about."""
    ids = [t.task_id for t in closing_report.final_work(conn, run_id)]
    rows = [r for r in db.task_rows_for_run(conn, run_id) if r["parent_task_id"] in ids and json.loads(r["payload"]).get("review")]
    for row in reversed(rows):
        text = handoff_notes._answer(conn, root, run_id, row["task_id"])
        if text:
            return handoff_notes.problems(text)[:MAX_REVIEW]
    return ""


def _routes(run, spec: dict) -> dict:
    """The same models as before: work kept on the PC must not reach a cloud model because the saved lists
    changed. A role that a part of the plan kept on the PC stays there."""
    models = dict(spec.get(hierarchy.KEY) or {})
    for part in (spec.get("loop_schema") or {}).get("sub_loops") or []:
        models |= {role: own for role, own in (part.get("role_models") or {}).items()
                   if own and all(c["provider_id"] == LOCAL for c in own)}
    routing = {role: r for role, r in ((spec.get("orchestration") or {}).get("role_routing") or {}).items() if role not in models}
    return {"provider_id": run["provider_id"], "preferred_backend": None if run["provider_id"] else LOCAL,
            "role_models": models, "role_routing": routing, "take_turns": spec.get(hierarchy.TURNS) or [],
            "chain_reviews": "orchestration" in spec or "loop_schema" in spec}


def _title(text: str) -> str:
    """What this run does, not what the old one did: its title is also the commit's subject."""
    words = " ".join(text.split())
    return "Fix: " + (words if len(words) <= 190 else words[:187].rsplit(" ", 1)[0] + "...")


def request(conn, root: Path, run_id: str, text: str, reviews: bool | None = None) -> RunCreate:
    run = db.run_row(conn, run_id)
    if run is None:
        raise NotFound("unknown run")
    removal.require_present(conn, run_id)
    if why := problem(conn, run):
        raise LeaseError(why)
    work, spec = closing_report.final_work(conn, run_id), json.loads(run["spec"])
    goal = str(spec.get("goal") or run["topic"])[:4000]
    prompt = f"Finished work has to be corrected. What is wrong, in the operator's words:\n{text.strip()}\n\nThe work was made for this:\n{goal}"
    if review := _review(conn, root, run_id):
        prompt += f"\n\nIts last review said:\n{review}"
    if run["repo_id"]:
        checks = ", ".join(sorted(closing_report.passing(conn, work)))
        prompt += ("\n\nThe repo already holds the finished work. Change only what the correction needs."
                   + (f"\nOn that work these checks pass, so none of its tests fails now: {checks}." if checks else "")
                   + "\n" + ALREADY)
    else:
        for task in work:
            answer = handoff_notes._answer(conn, root, run_id, task.task_id) or "(Only on the PC that wrote it.)"
            room = MAX_RESULT // len(work)
            prompt += f"\n\nThe finished work{' of ' + task.payload['sub_loop_id'] if task.payload.get('sub_loop_id') else ''}:\n"
            prompt += answer if len(answer) <= room else answer[:room] + "\n[cut here]"
        prompt += "\n\nReturn the whole corrected result, not only the changed lines."
    repo = {}
    if run["repo_id"]:
        repo = {"repo_id": run["repo_id"], "base_ref": combine.verified(conn, {"task_id": work[0].task_id, "attempt": work[0].attempt}),
                "stop_hook_policy": StopHookPolicy(**json.loads(run["stop_hook_policy"]))}
    model = {"model": spec["model"]} if spec.get("model") else {}
    routes = _routes(run, spec)
    if reviews is not None:
        routes["chain_reviews"] = reviews
    return RunCreate(topic=_title(text), max_retries=run["max_retries"],
                     spec={"prompt": prompt, "goal": f"Corrected: {text.strip()}\n\nStill true from before: {goal}" + (f"\n\n{ALREADY}" if run["repo_id"] else ""), **model},
                     **routes, **repo)


def attach(conn, run_id: str, old_id: str) -> None:
    """Only the PC that made the finished commit has it (reassign._free keeps the run there)."""
    conn.execute("UPDATE runs SET fix_of = ?, repo_node_id = (SELECT repo_node_id FROM runs WHERE run_id = ?) WHERE run_id = ?",
                 (old_id, old_id, run_id))
    db.add_event(conn, "run.fix", run_id=run_id, fixes=old_id)
