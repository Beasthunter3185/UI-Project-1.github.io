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
- `/runs` — Indexed interval run directories (`runs/YYYY/MM/DD/<topic_slug>_<id>/`) with `spec.json`, `summary.md`, `status.json`.

## Coding Conventions
- Keep modules small, clear, and ideally under 250 lines.
- Use explicit Pydantic v2 models / typed JSON schemas for tasks, nodes, leases, and stage transitions.
- Comment non-obvious networking, async loops, lease/TTL checks, and state transitions.
- Before editing multiple files, propose a 3-5 bullet plan and wait for confirmation if the scope is large.
- Do not introduce paid APIs, heavy containers, or extra frameworks without asking first.