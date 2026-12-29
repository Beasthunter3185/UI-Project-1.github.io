"""What the approval card shows for a plan, and the digest that ties an approval to it.

The digest covers everything an approval sets in motion: the plan, the repo, the base, the
checks, the tools and the models. Approving with a digest is refused once any of it differs.
Functions take a connection inside Database.transaction().
"""

import hashlib
import json

from . import combine, db, providers, repo_listing, repos, scope_overlap, tools
from .loop_schema import LoopSchema
from .role_models import LOCAL

KEY = "loop_schema"  # Same value as fanout.KEY, which imports this module.


def digest(run) -> str | None:
    """None if the run holds no plan."""
    spec = json.loads(run["spec"])
    if KEY not in spec:
        return None
    covered = {"schema": spec[KEY]["schema"], "combine": spec[KEY].get(combine.KEY, False), "role_models": spec.get("role_models"),
               "take_turns": spec.get("take_turns"),
               "model": spec.get("model"), "provider_id": run["provider_id"],
               "repo_id": run["repo_id"], "base_ref": run["base_ref"],
               "policy": run["stop_hook_policy"], "max_retries": run["max_retries"],
               "max_rounds": run["max_rounds"], "tools": run["tools"]}
    return hashlib.sha256(json.dumps(covered, sort_keys=True).encode()).hexdigest()


def _name(conn, provider_id: str | None) -> str:
    if provider_id in (None, LOCAL):
        return "ollama on the PC"
    row = providers.get_row(conn, provider_id)
    return row["label"] if row else "a provider that no longer exists"


def _models(conn, run, spec: dict, sub: dict) -> dict[str, list[str]]:
    """Per role, the models in the order they will be tried (same rules as hierarchy.wanted)."""
    found = {}
    for role in sub["roles"]:
        choices = (sub.get("role_models") or {}).get(role) \
            or (spec.get("role_models") or {}).get(role)
        if role == "developer" and spec.get("model"):  # A fixed model: no list applies.
            choices = [{"provider_id": run["provider_id"], "model": spec["model"]}]
        choices = choices or [{"provider_id": run["provider_id"]}]
        found[role] = [f"{_name(conn, c['provider_id'])}: {c.get('model') or 'default model'}"
                       for c in choices]
    return found


def _repo(conn, run) -> dict | None:
    if run["repo_id"] is None:
        return None
    repo, policy = repos.row(conn, run["repo_id"]), json.loads(run["stop_hook_policy"])
    return {"name": repo["name"], "base_ref": run["base_ref"] or repo["default_branch"],
            "checks": [{"name": c["name"], "required": c["required"]} for c in policy["checks"]],
            "allow_test_edits": policy["allow_test_edits"],
            "tools": tools.describe(conn, tools.for_run(run, repo))}


def _new_files(conn, run, plan: dict) -> dict[str, list[str]]:
    """Listed files that the base commit does not have. Empty if its names were not read."""
    found = repo_listing.names_at(conn, run["repo_id"], run["base_ref"]) if run["repo_id"] else None
    new = {s["sub_loop_id"]: [f for f in (s.get("brief") or {}).get("files", [])
                              if repo_listing.mark(found, f) == "new"] for s in plan["sub_loops"]}
    return {part: files for part, files in new.items() if files}


def _combined(held: dict, plan: dict) -> str:
    """Who reads the combined parts: a role, "nobody", or "" if nothing is combined."""
    if not held.get(combine.KEY):
        return ""
    roles = combine.spec("", LoopSchema(**plan))[0]["chain_roles"]
    return roles[1] if len(roles) > 1 else "nobody"


def facts(conn, run_id: str) -> dict:
    """digest, repo, models, new files and warnings of the plan a run holds; {} if it holds none."""
    run = db.run_row(conn, run_id)
    spec = json.loads(run["spec"])
    if KEY not in spec:
        return {}
    plan = spec[KEY]["schema"]
    return {"digest": digest(run), "repo": _repo(conn, run),
            "models": {s["sub_loop_id"]: _models(conn, run, spec, s) for s in plan["sub_loops"]},
            "proofs": {s["sub_loop_id"]: _models(conn, run, spec, {**s, "roles": ["tester"]})["tester"]
                       for s in plan["sub_loops"] if s.get("fixes_bug")},  # Who says whether the test shows the bug.
            "take_turns": spec.get("take_turns", []),
            "combine": _combined(spec[KEY], plan),
            "new_files": _new_files(conn, run, plan),
            "warnings": scope_overlap.warnings(LoopSchema(**plan).sub_loops)
            if run["repo_id"] else []}
