# Loop schema, checkpoints and action items (schema version 1)

Status: the models in `coordinator/loop_schema.py` implement this document. The
Scoper/Planner has **no runner yet**: only its output format is fixed here.

## Ground rules

- The coordinator stores metadata only. It never runs git, never commits, never pushes.
  The worker (`pc-worker-1`) owns the worktree: it makes the commits and reports
  `branch`, `base_sha` and artifact refs back with `POST /tasks/{id}/progress`.
- `BLOCKED` / `needs_review` stays sticky. Only `POST /runs/{id}/unblock` leaves it.
  Action items make the situation visible; they never change a run's state.
- No payload carries keys, lease ids, or provider response bodies.
- Unknown fields are rejected (`extra="forbid"`).

## IDs

- `run_id`: 8-64 alphanumeric characters (the coordinator issues 32 hex).
- `sub_loop_id`: `^[a-z0-9][a-z0-9_-]{0,39}$`, and it must not end in `-r<digits>`
  (that suffix is the branch collision marker). Tasks without
  `payload.sub_loop_id` belong to the sub-loop `main`.
- `attempt`: the task's claim count (`tasks.attempt`), starting at 1 for the first claim.

## Scoper / Planner output

```json
{
  "schema_version": 1,
  "topic": "Add a /health endpoint",
  "summary": "One endpoint, one test.",
  "assumptions": ["FastAPI app already exists"],
  "risks": ["Port clash with the dashboard"],
  "loop_schema": { "...": "a Loop Schema, below" }
}
```

## Loop Schema

```json
{
  "schema_version": 1,
  "run_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
  "requires_approval": true,
  "sub_loops": [
    {"sub_loop_id": "api", "goal": "Add GET /health",
     "roles": ["developer", "tester", "contrarian"], "depends_on": [], "max_attempts": 3},
    {"sub_loop_id": "docs", "goal": "Document it", "depends_on": ["api"]}
  ]
}
```

Rules: 1-20 sub-loops; ids unique; `depends_on` names existing sub-loops and has no cycle;
`roles` is a non-empty subset of developer/tester/contrarian (the review chain order);
`max_attempts` 1-10. `requires_approval: true` opens a `schema_needs_approval` action
item; nothing executes the schema until the operator resolves it.

## Progress report

Sent by the worker after a stage, a WIP commit or a snapshot:

```json
{
  "run_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
  "sub_loop_id": "api",
  "attempt": 1,
  "last_completed_stage": "RUN",
  "verdict": "PASS",
  "artifact_refs": ["<artifact_id>"],
  "open_blockers": [],
  "next_action": "tester review",
  "branch": "wip/a1b2c3d4e5f60718293a4b5c6d7e8f90/api",
  "base_sha": "0123456789abcdef0123456789abcdef01234567"
}
```

`last_completed_stage` and `verdict` may be `null` (nothing finished yet).
`POST /tasks/{task_id}/progress` (worker token) needs a live lease and a body
`{"node_id", "lease_id", "report"}`. The report must match the task: same `run_id`,
`attempt` equal to `tasks.attempt`, `sub_loop_id` equal to the task's sub-loop (409
otherwise), and the branch must follow the rules below (422 otherwise).

## Branches

| Branch | Purpose | Mutability |
|---|---|---|
| `wip/<run_id>/<sub_loop>` | progress commits | the owning worker may move it |
| `ckpt/<run_id>/<sub_loop>-a<attempt>` | verified snapshot | written once, never moved |
| `quarantine/<run_id>` | retries exhausted: last good state kept for inspection | written once, never deleted by automation |

- **Protected**: `main`, `master`, `develop`, `trunk`, `production`, `release/*`,
  `hotfix/*`, and the run's `base_branch`. A loop never writes or force-moves them.
- **Fallback**: if a name is taken by something that must not be moved (a `ckpt/` or
  `quarantine/` branch, or a `wip/` branch from a different base), use `<name>-r2`,
  `-r3`, ... (`fallback_branch`). Never overwrite.
- Any other branch name is refused (`assert_writable`).
- Nothing here pushes. If the operator wants a remote copy, they push by hand.

## Checkpoints (`checkpoints` table, append-only)

One row per stage change, written by `leases.advance` in the same transaction
(`source = 'stage'`: run, task, sub-loop, attempt, stage, verdict at that moment, role,
node), and one row per progress report (`source = 'report'`: plus branch, base_sha,
artifact refs, blockers, next action). `UPDATE` and `DELETE` are refused by triggers.
`GET /runs/{run_id}/checkpoints` (dashboard token) lists them in order.

## Action items (`action_items` table, `GET /action-items`)

At most one open item per (run, trigger, ref). Resolve one with
`POST /action-items/{id}/resolve` (dismisses it only; it does not unblock a run).

| Trigger | Opened when | ref | Closed when |
|---|---|---|---|
| `reenter_key` | a cloud task is held because its provider key is unavailable (RAM-only runtime key lost on restart, or no master key) | provider_id | a call to that provider succeeds |
| `node_offline_mid_loop` | a worker's lease expired, or it re-registered, while holding a task | task_id | the task is leased again |
| `schema_needs_approval` | a Loop Schema with `requires_approval` is waiting (no producer yet) | schema id | the operator resolves it |
| `retries_exhausted` | a FAIL used up `runs.max_retries` or the review rework budget | task_id | `POST /runs/{id}/unblock`, or dismissed |

Switching compute OFF on purpose is not an offline event. A `BLOCK` verdict does not
open `retries_exhausted` (it is not a spent retry budget); the run is `needs_review` as before.

## OpenRouter `free_only`

`providers.free_only` (default 0, openrouter providers only). When set, a model must end
in `:free` or equal `openrouter/free`. Checked at provider create/update, at task and run
creation (including role routing and runtime `default_model`), again when the cloud
runner executes the task (a violation is a `BLOCK`, no request is sent), and the live
model list is trimmed to allowed ids.
