# UI-Project-1.github.io

Hybrid Agent Command Center: a coordinator, worker PCs running local models, and a dashboard.
Developer notes are in `CLAUDE.md` and `docs/`.

- Before a run: `python -m worker_node.preflight` on each PC, `python -m coordinator.setup_check` for the setup.
- After a run: its story is on the DAG & Loops tab and at the top of its `summary.md`.

See `docs/preflight-and-run-story.md`.
