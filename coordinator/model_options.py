"""Models a planner may suggest, as short codes (m1, m2).

Only models that already pass hierarchy.check for a role are offered: no disabled provider, no
paid OpenRouter model, no Ollama -cloud model, and for a repo only what it allows. The planner
answers with codes, so it cannot name anything else, and a suggestion does nothing until the
operator accepts it. The order says nothing about quality. Measured speed is shown to the operator
only. Functions take a connection inside Database.transaction().
"""

import time

from . import app_config, hierarchy, providers, repos, runtime_keys
from .node_store import list_nodes
from .role_models import LOCAL, dump

ROLES = ("developer", "tester", "contrarian")
PER_PROVIDER, MOST = 6, 20


def _measured(conn, model: str) -> float | None:
    """The last timed generation of this model on the PC. Never an estimate."""
    row = conn.execute(
        "SELECT output_tokens / duration_seconds FROM token_usage WHERE provider_id IS NULL "
        "AND model = ? AND duration_source = 'backend' AND output_tokens IS NOT NULL "
        "AND duration_seconds > 0 ORDER BY usage_id DESC LIMIT 1", (model,)).fetchone()
    return row and row[0]


def _choices(conn, cache) -> list[dict]:
    saved = [c for choices in dump(app_config.load(conn).role_models).values() for c in choices]

    def some(provider_id: str, names: list[str]) -> list[dict]:
        own = [c["model"] for c in saved if c["provider_id"] == provider_id and c.get("model")]
        return [{"provider_id": provider_id, "model": m} for m in
                list(dict.fromkeys(m for m in own + names if m))[:PER_PROVIDER]]

    installed = [m for node in list_nodes(conn) for m in node.hardware.get("local_models") or []
                 if isinstance(m, str) and "embed" not in m.lower()]
    found = some(LOCAL, installed)
    for row in conn.execute("SELECT * FROM providers WHERE enabled = 1 ORDER BY created_at"):
        source = runtime_keys.source(row)
        if source == "none":
            continue
        used = runtime_keys.effective(row)
        # Only a list that is already in memory: planning never waits for a provider's catalog.
        entry = cache.get(row["provider_id"], (used["base_url"], source), time.time(), True)
        names = [m for m in (entry[2] if entry else [])
                 if row["kind"] != providers.Kind.OPENROUTER or providers.is_free_model(m)]
        found += some(row["provider_id"], [used["default_model"], *names])
    return found


def build(conn, cache, repo_ids: list[str]) -> dict[str, dict]:
    """{code: {provider_id, model, roles, tokens_per_sec}}. A role is listed if every repo allows it."""
    rows = [repos.row(conn, r) for r in repo_ids] or [None]

    def allowed(role: str, choice: dict) -> bool:
        try:
            for repo in rows:
                hierarchy.check(conn, role, choice, repo)
        except providers.ProviderConflict:
            return False
        return True

    options = {}
    for choice in _choices(conn, cache):
        roles = [r for r in ROLES if allowed(r, choice)]
        if roles and len(options) < MOST:
            options[f"m{len(options) + 1}"] = {**choice, "roles": roles, "tokens_per_sec":
                _measured(conn, choice["model"]) if choice["provider_id"] == LOCAL else None}
    return options


def text(options: dict[str, dict]) -> str:
    return "\n".join(f"{code} = {o['model']} ({'on the PC' if o['provider_id'] == LOCAL else 'cloud'}): "
                     + ", ".join(o["roles"]) for code, o in options.items())


def suggested(models, roles: list[str], options: dict[str, dict]) -> dict[str, dict]:
    """The valid part of one plan part's `models` object. Everything else is dropped."""
    found = {}
    for role, code in (models.items() if isinstance(models, dict) else ()):
        option = options.get(code) if isinstance(code, str) else None
        if option and role in option["roles"] and role in roles:
            found[role] = {k: option[k] for k in ("provider_id", "model", "tokens_per_sec")}
    return found
