"""Repository registry (dashboard) and stop_hook gate results (worker reports, dashboard reads)."""

from fastapi import APIRouter, Request, Response

from .. import bug_proof, db, file_scope, gates, leases, outcomes, repos, tools
from ..gate_models import GateOutcome, Repo, RepoCreate, RepoUpdate
from ..models import GateReport, Verdict
from .common import DASHBOARD, WORKER, tx

router = APIRouter()


@router.get("/repos", response_model=list[Repo], dependencies=DASHBOARD)
def list_repos(request: Request):
    with tx(request) as conn:
        return repos.list_all(conn)


@router.get("/tools", response_model=list[tools.Tool], dependencies=DASHBOARD)
def list_tools(request: Request):
    """Installed on some PC. PATCH /repos/{id} with `tools` switches them on for a repo."""
    with tx(request) as conn:
        return tools.offered(conn)


@router.post("/repos", response_model=Repo, status_code=201, dependencies=DASHBOARD)
def create_repo(body: RepoCreate, request: Request):
    with tx(request) as conn:
        return repos.create(conn, body)


@router.patch("/repos/{repo_id}", response_model=Repo, dependencies=DASHBOARD)
def update_repo(repo_id: str, body: RepoUpdate, request: Request):
    with tx(request) as conn:
        return repos.update(conn, repo_id, body)


@router.delete("/repos/{repo_id}", status_code=204, dependencies=DASHBOARD)
def delete_repo(repo_id: str, request: Request):
    """Forgets the registration only. Nothing on any PC is deleted."""
    with tx(request) as conn:
        repos.delete(conn, repo_id)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/gate", response_model=GateOutcome, dependencies=WORKER)
def report_gate(task_id: str, body: GateReport, request: Request):
    """Store the checks' results. If a required one did not pass, the attempt ends here."""
    with tx(request) as conn:
        leases.require_running(conn, task_id, body.node_id, body.lease_id)
        task = leases.get_task(conn, task_id)
        refused = file_scope.problem(body.changed_files, task.allowed_files) or bug_proof.problem(task, body.changed_files)
        if refused:  # Before anything is recorded, so these results can never count as passed.
            outcomes.record_verdict(conn, task_id, body.node_id, body.lease_id, Verdict.FAIL,
                                    refused[:500], refused)
            return GateOutcome(passed=False, attempt=task.attempt)
        outcome = gates.record(conn, task, body.node_id, body.head_sha, body.results, body.failing)
        if outcome.passed and task.bug_step == bug_proof.TEST:
            bug_proof.shown(conn, task, body.changed_files)
        if not outcome.passed:
            reason, critique = gates.critique(conn, task)
            outcomes.record_verdict(conn, task_id, body.node_id, body.lease_id, Verdict.FAIL,
                                    reason, critique)
        return outcome


@router.get("/runs/{run_id}/gates", dependencies=DASHBOARD)
def list_gates(run_id: str, request: Request):
    with tx(request) as conn:
        if db.run_row(conn, run_id) is None:
            raise leases.NotFound("unknown run")
        return gates.for_run(conn, run_id)
