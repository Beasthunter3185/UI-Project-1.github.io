# Project: Hybrid Agent Command Center

## Goal
Build a mobile-accessible web command center and hybrid compute mesh:
- Always-on lightweight cloud coordinator (Python 3.11+, FastAPI, Uvicorn, SQLite WAL).
- Permission-gated secondary PC worker node (hardware spec profiler + explicit ON/OFF burst toggle + local Ollama / Hugging Face runner).
- 6-stage orbital telemetry UI (`FAN OUT` -> `ISOLATE` -> `RUN` -> `GOVERN` -> `TRACE` -> `REACH`) driven by real JSON state objects.

## Budget & Runtime Rules (CRITICAL)
- Claude Code Pro is used ONLY during interactive development—NEVER inside runtime code or background workers.
- ZERO paid runtime dependencies: runtime inference must use free-tier APIs (e.g., Gemini Flash, Groq) or local models on the secondary PC.
- Secondary PC jobs MUST verify `compute_enabled == True` and an active lease TTL (e.g., 60s lease, 20s heartbeat) before and during execution; release leased tasks cleanly on toggle-off, disconnect, or lease expiry.

## Architecture & Directory Layout
- `/coordinator` — FastAPI backend, SQLite WAL state/index DB (`state.db`), REST control endpoints, SSE telemetry stream.
- `/worker_node` — Secondary PC daemon: hardware profiler, heartbeat loop, burst lease toggle, local Ollama/HF runner.
- `/dashboard` — Mobile-first responsive web UI (HTML/CSS/JS Canvas orbital rings + approval/control cards).
- `/runs` — Indexed run directories (`runs/<YYYY-MM-DD>/<topic_slug>_<run_id>/`, date in UTC) with `spec.json`, `summary.md`, `status.json`.

## Database Invariants (`schema.sql`, `db.py`, `migrate.py`)
- Every connection goes through `db.connect`: WAL, `foreign_keys=ON`, `busy_timeout=5000`. Writes use `Database.transaction()` (`BEGIN IMMEDIATE`).
- `schema.sql` is idempotent and is the target shape. A new column on an existing table also goes in `migrate.ADDED_COLUMNS`; bump `SCHEMA_VERSION`. Upgrades run at startup in one transaction.
- The `leases` table decides whether a lease is live. `tasks.lease_id` mirrors it and is never returned by the API.
- Role-restricted tasks are claimable only with an approved role (`node_roles.approved`). Revoking a role releases its leases. Tasks in a `BLOCKED` run are not claimable.
- Artifact identity is `(run_id, task_id, kind, filename)`; `rel_path` is unique. Paths stored in the DB are relative to the runs root.

## Auth
- Two Bearer tokens that must differ: `WORKER_AUTH_TOKEN`, `DASHBOARD_AUTH_TOKEN`. Never log them.
- Worker: register, heartbeat, claim, advance, fail, upload. Dashboard: compute toggle, role approval, node list, create tasks, run create/list/read, download, SSE, upload. Both: read a task.

## Artifact Uploads
- `POST /runs/{run_id}/artifacts?role=&filename=[&kind=output]`, raw request body (no multipart), max 10 MiB. `Content-Type` is stored as metadata; downloads are always attachments.
- Workers must send `X-Task-Id`, `X-Node-Id`, `X-Lease-Id`. The lease is checked before reading the body and again before publishing.
- Temp file, SHA-256, atomic rename; all paths resolved inside the runs root. Re-uploading the same identity overwrites.

## Testing
- `pip install -r coordinator/requirements-dev.txt`, then `python -m pytest` from the repo root.
- Tests and smoke runs use temporary DB and runs-root paths (`create_app(db_path=..., runs_root=...)`), never `coordinator/state.db` or `runs/`.

## Coding Conventions
- Keep modules small, clear, and ideally under 250 lines.
- Use explicit Pydantic v2 models / typed JSON schemas for tasks, nodes, leases, and stage transitions.
- Comment non-obvious networking, async loops, lease/TTL checks, and state transitions.
- Before editing multiple files, propose a 3-5 bullet plan and wait for confirmation if the scope is large.
- Do not introduce paid APIs, heavy containers, or extra frameworks without asking first.