"""Repository registry, and how repo tasks are bound to a branch, a base commit and a PC.

The coordinator only stores this. Workers do all git work (worker_node/worktrees.py).
Functions take a connection inside Database.transaction().
"""

import json
import time
import uuid

from . import bug_proof, combine, db, project_checks, tools
from .app_config import allowed_checks as config_checks
from .errors import LeaseError, NotFound
from .gate_models import PROJECT, Repo, RepoAssignment, RepoCreate, RepoUpdate, StopHookPolicy
from .loop_schema import DEFAULT_SUB_LOOP, wip_branch
from .providers import ProviderConflict

# SQL for a claim. Tasks aliased t, runs aliased r; parameters: JSON list of folders, node_id.
# A repo task goes only to a worker that has the folder, and a run stays on one PC because its
# branches exist only there.
# A repo task without a run asks for file names, which only newer workers can do.
CAN_LOOK = ("(json_extract(n.hardware, '$.repo_look') = 1 OR NOT EXISTS "  # repo_looks.py
            "(SELECT 1 FROM repo_looks k WHERE k.task_id = t.task_id))")
CLAIMABLE = ("(t.repo_id IS NULL OR EXISTS (SELECT 1 FROM repos rp JOIN json_each(?) have "
             "ON have.value = rp.root_path COLLATE BINARY JOIN nodes n ON n.node_id = ? "
             "WHERE rp.repo_id = t.repo_id AND IFNULL(r.repo_node_id, n.node_id) = ? "
             "AND (t.run_id IS NOT NULL OR json_extract(n.hardware, '$.repo_listing') = 1) "
             f"AND {combine.CAN_MERGE} AND {bug_proof.CAN_PROVE} AND {CAN_LOOK} AND {project_checks.CAN_CHECK}))")


def row(conn, repo_id: str):
    found = conn.execute("SELECT * FROM repos WHERE repo_id = ?", (repo_id,)).fetchone()
    if found is None:
        raise NotFound("unknown repo")
    return found


def list_all(conn) -> list[Repo]:
    return [project_checks.add(conn, Repo(**dict(r))) for r in conn.execute("SELECT * FROM repos ORDER BY name").fetchall()]


def create(conn, body: RepoCreate) -> Repo:
    if conn.execute("SELECT 1 FROM repos WHERE name = ? OR root_path = ?",
                    (body.name, body.root_path)).fetchone():
        raise LeaseError("a repo with that name or root_path already exists")
    repo = Repo(repo_id=uuid.uuid4().hex, created_at=time.time(), **body.model_dump())
    db._insert(conn, "repos", {**repo.model_dump(exclude={"project_checks", "apart"}), "tools": "[]"})
    db.add_event(conn, "repo.created", repo_id=repo.repo_id, name=repo.name)
    return repo


def update(conn, repo_id: str, body: RepoUpdate) -> Repo:
    found = row(conn, repo_id)
    if body.tools is not None:
        tools.set_for_repo(conn, found, body.tools)
    conn.execute("UPDATE repos SET allow_cloud_review = IFNULL(?, allow_cloud_review), "
                 "url = IFNULL(?, url) WHERE repo_id = ?", (body.allow_cloud_review, body.url, repo_id))
    return project_checks.add(conn, Repo(**dict(row(conn, repo_id))))


def delete(conn, repo_id: str) -> None:
    row(conn, repo_id)
    if conn.execute("SELECT 1 FROM runs WHERE repo_id = ?", (repo_id,)).fetchone():
        raise LeaseError("runs refer to this repo, so it cannot be deleted")
    if conn.execute("SELECT 1 FROM schematic_sources WHERE repo_id = ?", (repo_id,)).fetchone() \
            or conn.execute("SELECT 1 FROM repo_listings WHERE repo_id = ?", (repo_id,)).fetchone():
        raise LeaseError("a plan refers to this repo, so it cannot be deleted")
    conn.execute("DELETE FROM repos WHERE repo_id = ?", (repo_id,))


def check_run(conn, body, route: dict) -> None:
    """Refuse a repo run whose routing would send work or diffs somewhere not allowed."""
    if body.repo_id is None:
        return
    repo = row(conn, body.repo_id)
    allowed = config_checks(conn)
    wanted = [c.name for c in body.stop_hook_policy.checks]
    # allowed_checks is about the fixed ones. A project's own were allowed by the owner of the PC that offers them.
    extra = [c for c in wanted if not c.startswith(PROJECT) and c not in allowed]
    if extra:
        raise ProviderConflict(f"checks not allowed by the saved settings: {', '.join(extra)}")
    project_checks.require(conn, repo, wanted)
    for role in ("developer", "tester", "contrarian"):
        if role in body.role_models:
            continue  # hierarchy.validate checks each entry of a model list.
        own = body.role_routing.get(role)
        if own and (own.provider_id or own.preferred_backend):
            cloud = {own.provider_id, own.preferred_backend} - {None, "ollama"}
        else:
            cloud = route["provider_id"]
        if cloud:
            check_cloud(repo, review=role != "developer")


def check_cloud(repo, review: bool) -> None:
    if not review:
        raise ProviderConflict("work on a repo runs on a local worker, not a cloud provider")
    if not repo["allow_cloud_review"]:
        raise ProviderConflict("this repo does not allow cloud reviewers (allow_cloud_review)")


def _sub_loop(payload: dict) -> str:
    return payload.get("sub_loop_id") or DEFAULT_SUB_LOOP


def bind_new_task(conn, run_id: str | None, payload: dict, provider_id: str | None,
                  allowed_files: list[str] | None = None) -> dict:
    """Extra columns for a new task. Only tasks that change files are bound to the repo;
    a review reads the verified diff like any other output, so any worker can take it."""
    run = db.run_row(conn, run_id) if run_id else None
    bound, review = run is not None and run["repo_id"] is not None, payload.get("review") is True
    if allowed_files and (review or not bound):
        raise ProviderConflict("allowed_files needs a task that changes files in a repo run")
    if not bound:
        return {}
    repo = row(conn, run["repo_id"])
    if provider_id:
        check_cloud(repo, review)
    if review:
        return {}
    sub_loop = _sub_loop(payload)
    if _work_task(conn, run_id, sub_loop) is not None:
        raise LeaseError(f"sub-loop {sub_loop} already has a task that changes files")
    return {"allowed_files": allowed_files or None,
            "repo_id": repo["repo_id"], "work_branch": wip_branch(run_id, sub_loop),
            "worktree_path": f"{repo['root_path']}/{run_id}/{sub_loop}"}


def _work_task(conn, run_id: str, sub_loop: str):
    return conn.execute(
        "SELECT * FROM tasks WHERE run_id = ? AND repo_id IS NOT NULL AND "
        "IFNULL(json_extract(payload, '$.sub_loop_id'), ?) = ?",
        (run_id, DEFAULT_SUB_LOOP, sub_loop)).fetchone()


def _start_commit(conn, task) -> str | None:
    """Where the branch starts: fixed once known, so a retry never moves its base."""
    if task.base_sha:
        return task.base_sha
    needs = task.payload.get("depends_on") or []
    if len(needs) > 1 and not combine.is_combined(task):
        return None  # Starts from a merge that the PC makes and reports (combine.py).
    if len(needs) == 1:
        before = _work_task(conn, task.run_id, needs[0])
        if not before:
            raise LeaseError("the sub-loop this one depends on has no verified commit")
        return combine.verified(conn, before)
    # Independent sub-loops of one run share a base, and so does their combination, even if the base branch moves meanwhile.
    peer = conn.execute(
        "SELECT base_sha FROM tasks WHERE run_id = ? AND base_sha IS NOT NULL "
        "AND json_extract(payload, '$.depends_on') IS NULL LIMIT 1", (task.run_id,)).fetchone()
    return peer["base_sha"] if peer else None


def assignment(conn, task) -> RepoAssignment | None:
    """The claim reply's repo part. Also ties the run to the PC that now holds the task."""
    if task is None or task.repo_id is None or task.run_id is None:  # No run: a file listing.
        return None
    run, repo = db.run_row(conn, task.run_id), row(conn, task.repo_id)
    conn.execute("UPDATE runs SET repo_node_id = IFNULL(repo_node_id, ?) WHERE run_id = ?",
                 (task.claimed_by, task.run_id))
    return RepoAssignment(
        root_path=repo["root_path"], base_ref=run["base_ref"] or repo["default_branch"],
        base_sha=_start_commit(conn, task), work_branch=task.work_branch,
        worktree_path=task.worktree_path,
        policy=StopHookPolicy(**json.loads(run["stop_hook_policy"])),
        allowed_files=task.allowed_files, merges=combine.merges(conn, task),
        combine=combine.is_combined(task), bug=bug_proof.step(conn, task), known=bug_proof.known(conn, task),
        repeat=bug_proof.forgives(conn, task) or task.bug_step is not None, tools=tools.for_run(run, repo))


def record_base(conn, task, branch: str, base_sha: str) -> None:
    """The worker reports where its branch starts. The first report is final."""
    if task.repo_id is None:
        return
    if len(base_sha) < 40:
        raise LeaseError("base_sha must be the full commit id")
    if branch != task.work_branch:
        raise LeaseError("report names a different branch than this task's")
    expected = _start_commit(conn, task)
    if expected and expected != base_sha:
        raise LeaseError("report names a different base commit than this task's")
    conn.execute("UPDATE tasks SET base_sha = ? WHERE task_id = ?", (base_sha, task.task_id))
