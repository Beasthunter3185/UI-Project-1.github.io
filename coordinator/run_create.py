"""Creates a run: its row, its directory and, unless told not to, its first task.

Shared by POST /runs and the schematic hand-off (routes/schematics.py).
"""

import shutil
import time
import uuid

from . import app_config, artifacts, chain, db, hierarchy, leases, providers, repos, routing
from .models import Run, RunCreate
from .role_models import dump

ROLES = ("developer", "tester", "contrarian")


def _role_models(conn, body: RunCreate, repo) -> dict:
    """The run's own lists, plus the saved list of every role the request left open.

    They are copied onto the run, so changing the settings later never changes a run that exists.
    """
    models = dump(body.role_models)
    hierarchy.validate(conn, models, repo)
    if not body.provider_id and not body.preferred_backend and "model" not in body.spec:
        saved = dump(app_config.load(conn).role_models)
        models |= {role: saved[role] for role in ROLES
                   if role in saved and role not in models and role not in body.role_routing}
    for role, choices in models.items():
        if hierarchy.pick(conn, role, choices, repo) is None:
            raise providers.ProviderConflict(f"no model in the {role} list can be used now")
    return models


def _routing(conn, body: RunCreate, master_key) -> tuple[dict, dict]:
    route = routing.resolve(conn, body.provider_id, body.preferred_backend, check_role=False)
    repos.check_run(conn, body, route)
    chain.validate_routes(conn, body.role_routing, master_key)
    models = _role_models(conn, body, repos.row(conn, body.repo_id) if body.repo_id else None)
    if route["provider_id"]:
        route["model"] = None  # Each task takes its provider's model.
    return route, models


def create(state, body: RunCreate, after=None) -> Run:
    """`after(conn, run)` runs in the transaction that inserts the run; an error undoes it all."""
    run_id, now, master_key = uuid.uuid4().hex[:12], time.time(), state.settings.master_key
    slug, relative = artifacts.run_relative_path(body.topic, run_id, now)
    with state.db.transaction() as conn:
        route, models = _routing(conn, body, master_key)
        rounds = body.max_rounds or (
            app_config.load(conn).default_max_rounds if body.repo_id else None)
        turns = app_config.load(conn).take_turns if body.take_turns is None else body.take_turns
        tools = repos.row(conn, body.repo_id)["tools"] if body.repo_id else []
    spec = dict(body.spec)
    if models:
        spec[hierarchy.KEY] = models
    if turns:  # Also for a sub-loop's own lists.
        spec[hierarchy.TURNS] = sorted(set(turns))
    if body.auto_fan_out and body.chain_reviews:
        # Read back by chain.on_done; never sent to workers (the task payload omits it).
        spec["orchestration"] = {"chain_reviews": True, "role_routing": {
            role: r.model_dump(exclude_none=True) for role, r in body.role_routing.items()}}
    run = Run(run_id=run_id, topic_slug=slug, run_dir=relative, created_at=now, updated_at=now,
              **route, spec=spec, max_rounds=rounds, tools=tools,
              **body.model_dump(exclude={"provider_id", "preferred_backend", "auto_fan_out",
                                         "chain_reviews", "role_routing", "role_models", "take_turns", "spec",
                                         "max_rounds"}))
    artifacts.create_run_dir(state.runs_root, relative, run.model_dump(mode="json"))
    try:
        with state.db.transaction() as conn:
            db.insert_run(conn, run.model_dump(mode="json",
                                               exclude={"slug", "path", "work_branch"}))
            db.add_event(conn, "run.created", run_id=run_id, topic=body.topic)
            if body.auto_fan_out:
                # Same transaction: if routing rejects the role, the run row rolls
                # back and the directory is removed below. create_task syncs the run.
                seed = chain.developer_route(body, route, models)
                payload = {"prompt": body.topic, **body.spec}
                if model := seed.pop("model"):
                    payload["model"] = model
                leases.create_task(conn, body.topic, payload, run_id=run_id, role="developer",
                                   **seed, master_key=master_key)
            if after is not None:
                after(conn, run)
    except BaseException:
        # No index row, so do not leave an orphan directory behind.
        shutil.rmtree(artifacts.resolve_inside(state.runs_root, relative), ignore_errors=True)
        raise
    return run
