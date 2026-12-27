"""Is the whole setup ready for a run? Reads the coordinator's API; changes nothing.

    python -m coordinator.setup_check [--run RUN_ID] [--json]

Needs DASHBOARD_AUTH_TOKEN (never printed) and COORDINATOR_URL (default http://127.0.0.1:8000).
Each PC checks its own side with `python -m worker_node.preflight`.
Exit code 0 when nothing failed (warnings allowed), 1 otherwise, 2 when it cannot ask.
"""

import argparse
import os
import sys

import httpx

from .checkup import Check, exit_code, failed, passed, render, skipped, warned

DEFAULT_URL = "http://127.0.0.1:8000"
CLOUD_NODE = "coordinator-cloud"  # routing.CLOUD_NODE, not imported to keep this light.
WHAT_ITEMS_MEAN = {
    "schema_needs_approval": "a plan waits for your approval in Alerts",
    "retries_exhausted": "a task used up its retries",
    "node_offline_mid_loop": "a PC went offline in the middle of a task",
    "reenter_key": "a provider key must be entered again",
    "review_blocked": "a reviewer blocked the work and you decide",
    "repo_setup_suggested": "a repo setup is suggested",
}


def _ready_pcs(nodes: list[dict]) -> list[dict]:
    return [n for n in nodes if n["node_id"] != CLOUD_NODE and n.get("online") and n.get("compute_enabled")]


def check_pcs(nodes: list[dict]) -> list[Check]:
    pcs = [n for n in nodes if n["node_id"] != CLOUD_NODE]
    if not pcs:
        return [warned("PCs", "No PC has registered yet, so only cloud models can work.",
                       "Start the worker app (or python -m worker_node) on a PC.")]
    checks = []
    for n in pcs:
        name, roles = f"PC {n['node_id']}", ", ".join(n.get("approved_roles") or []) or "none"
        model = n.get("active_model") or "no model yet"
        if not n.get("online"):
            checks.append(warned(name, "Offline: no heartbeat in the last minute.",
                                 "Check that its worker is running and Tailscale is on."))
        elif not n.get("compute_enabled"):
            checks.append(warned(name, f"Online but compute is OFF, so it takes no work. Roles: {roles}.",
                                 "Turn it ON on the Nodes tab."))
        elif not n.get("approved_roles"):
            checks.append(warned(name, "Online and ON, but no role is approved, so it can take only "
                                       "tasks without a role.", "Approve roles on the Nodes tab."))
        else:
            checks.append(passed(name, f"Online and ON. Roles: {roles}. Model: {model}."))
    return checks


def check_providers(providers: list[dict], sources: dict[str, str]) -> list[Check]:
    enabled = [p for p in providers if p.get("enabled")]
    if not enabled:
        return [skipped("Cloud models", "None enabled: everything runs on your PCs.")]
    checks = []
    for p in enabled:
        name = f"Cloud {p.get('label') or p['kind']}"
        if sources.get(p["provider_id"], "none") == "none":
            checks.append(failed(name, "Enabled, but it has no API key.",
                                 "Enter the key on the Settings tab, or disable this provider."))
        else:
            checks.append(passed(name, f"Enabled with a key. Model: {p.get('default_model') or '?'}."))
    return checks


def check_items(items: list[dict]) -> Check:
    if not items:
        return passed("Needs you", "Nothing is waiting for you.")
    kinds = sorted({WHAT_ITEMS_MEAN.get(i["trigger"], i["trigger"]) for i in items})
    return warned("Needs you", f"{len(items)} open item(s): {'; '.join(kinds)}.", "Open the Alerts tab.")


def _can_run(task: dict, ready: list[dict], providers: dict[str, dict], sources: dict[str, str]) -> str | None:
    """Why nothing can take this queued task now, or None if something can."""
    role = task.get("role")
    if task.get("provider_id"):
        p = providers.get(task["provider_id"])
        if p is None or not p.get("enabled"):
            return "its cloud provider is missing or disabled"
        if sources.get(p["provider_id"], "none") == "none":
            return "its cloud provider has no API key"
        if role and p.get("allowed_roles") and role not in p["allowed_roles"]:
            return f"its cloud provider does not allow the {role} role"
        return None
    if not any(role is None or role in (n.get("approved_roles") or []) for n in ready):
        return (f"no PC that is online and ON has the {role} role approved" if role
                else "no PC is online and ON")
    return None


def check_run(run: dict, nodes: list[dict], providers: list[dict], sources: dict[str, str],
              waiting: list[dict]) -> list[Check]:
    name, topic = "Run", run.get("topic", "")[:80]
    if run.get("removed_at"):
        return [failed(name, f"\"{topic}\" was removed.", "Restore it from the run list first.")]
    if run.get("stage") == "BLOCKED":
        return [failed(name, f"\"{topic}\" is BLOCKED.", "Read its story, fix the cause, then Unblock.")]
    if run.get("stage") == "REACH":
        return [passed(name, f"\"{topic}\" is already finished.")]
    checks = [passed(name, f"\"{topic}\" is at {run.get('stage')} ({run.get('status')}).")]
    by_id, ready = {p["provider_id"]: p for p in providers}, _ready_pcs(nodes)
    for task in run.get("tasks") or []:
        if task.get("status") != "queued":
            continue
        role = task.get("role") or "task"
        why = _can_run(task, ready, by_id, sources)
        if why:
            checks.append(failed(f"Queued {role}", f"Nothing can take it: {why}.",
                                 "Fix that on the Nodes or Settings tab."))
        else:
            checks.append(passed(f"Queued {role}", "Something can take it."))
    if run.get("repo_id"):
        holder = run.get("repo_node_id")
        checks.append(warned("Repo", "Repo runs go only to a PC whose WORKER_REPOS_ROOT holds this repo "
                                     "and that allows checks" + (f"; this run stays on {holder}" if holder else "") + ".",
                             "Run python -m worker_node.preflight on that PC.")
                      if not holder or holder not in {n["node_id"] for n in ready} else
                      passed("Repo", f"Its PC, {holder}, is online and ON."))
    stuck = [w for w in waiting if w.get("run_id") == run.get("run_id")]
    if stuck:
        checks.append(warned("Waiting", f"{len(stuck)} task(s) of this run wait for a PC.",
                             "Turn a PC ON, or let them move to a cloud model if their role has a list."))
    return checks


def gather(http: httpx.Client, run_id: str | None = None) -> list[Check]:
    """Ask the coordinator. Raises httpx.HTTPError when it cannot be asked at all."""
    try:
        reply = http.get("/nodes")
    except httpx.HTTPError as exc:
        return [failed("Coordinator", f"Could not reach {http.base_url} ({type(exc).__name__}).",
                       "Check that it is running and that COORDINATOR_URL is right.")]
    if reply.status_code in (401, 403):
        return [failed("Coordinator", "It refused DASHBOARD_AUTH_TOKEN.", "Copy the token again.")]
    reply.raise_for_status()
    nodes = reply.json()
    providers = http.get("/providers").raise_for_status().json()
    sources = {}
    for p in providers:
        if p.get("enabled"):
            config = http.get(f"/providers/{p['provider_id']}/config")
            sources[p["provider_id"]] = config.json().get("source", "none") if config.is_success else "none"
    items = http.get("/action-items").raise_for_status().json()
    checks = [passed("Coordinator", f"Reached {http.base_url}; the dashboard token is accepted."),
              *check_pcs(nodes), *check_providers(providers, sources), check_items(items)]
    if not _ready_pcs(nodes) and not any(p.get("enabled") for p in providers):
        checks.append(failed("Workers", "No PC is online and ON, and no cloud model is enabled: "
                                        "nothing can do any work.", "Turn a PC ON on the Nodes tab."))
    if run_id:
        found = http.get(f"/runs/{run_id}")
        if found.status_code == 404:
            return [*checks, failed("Run", f"No run {run_id}.", "Copy the run ID from the run bar.")]
        waiting = http.get("/nodes/waiting").raise_for_status().json()
        checks += check_run(found.raise_for_status().json(), nodes, providers, sources, waiting)
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that the setup is ready for a run.")
    parser.add_argument("--run", help="also check this run's queued tasks")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    token = os.environ.get("DASHBOARD_AUTH_TOKEN", "").strip()
    if not token:
        print("Set DASHBOARD_AUTH_TOKEN first (it is never printed).", file=sys.stderr)
        return 2
    url = os.environ.get("COORDINATOR_URL", "").strip() or DEFAULT_URL
    with httpx.Client(base_url=url, timeout=10, trust_env=False,
                      headers={"Authorization": f"Bearer {token}"}) as http:
        try:
            checks = gather(http, args.run)
        except httpx.HTTPError as exc:
            print(f"The coordinator gave an unexpected answer ({type(exc).__name__}).", file=sys.stderr)
            return 2
    print(render("Preflight for the coordinator" + (f" and run {args.run}" if args.run else ""),
                 checks, args.json))
    return exit_code(checks)


if __name__ == "__main__":
    sys.exit(main())
