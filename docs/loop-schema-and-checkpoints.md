# Loop schema, checkpoints and action items (schema version 1)

Status: the models in `coordinator/loop_schema.py` implement this document. The
Scoper has **no runner**: a Loop Schema is submitted by the operator through the API, or made from
a schematic (`schematics-and-model-lists.md`), which also describes the sub-loop fields `brief` and
`role_models`.

## Ground rules

- The coordinator stores metadata only. It never runs git, never commits, never pushes.
  The worker (`pc-worker-1`) owns the worktree: it makes the commits and reports
  `branch`, `base_sha` and artifact refs back with `POST /tasks/{id}/progress`.
- `BLOCKED` / `needs_review` stays sticky. Only `POST /runs/{id}/unblock` and
  `/accept-review` (see Accept anyway) leave it.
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

## Handoff packet (`ProgressReport`)

The handoff packet is the progress report below: an artifact of references, never a raw
transcript. In code it is `loop_schema.ProgressReport`; "handoff_packet" is the product
name for the same JSON. Fields: `run_id`, `sub_loop_id`, `attempt`, `last_completed_stage`,
`verdict`, `artifact_refs`, `open_blockers`, `next_action`, `branch`, `base_sha`.
Status: **implemented** (model, endpoint, storage).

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

## Sub-loops, `depends_on` and the plan_review gate (implemented)

Handshake: scope -> Loop Schema -> optional `plan_review` gate -> fan-out. Code:
`coordinator/fanout.py`, routes in `routes/fanout.py` (dashboard token).

- `POST /runs/{id}/loop-schema` (body: a Loop Schema) stores it on the run as the reserved
  spec key `loop_schema` (`{schema, status: pending|approved|rejected, decided_at}`; callers may
  not send that key). 409 if the `run_id` differs, a schema is already pending/approved, or the
  run already has tasks (create the run with `auto_fan_out: false` for this flow).
- `requires_approval: true` (the default): status `pending`, one open `schema_needs_approval`
  item (ref = run id), and **no tasks**. This is the `plan_review` gate. It is not a run stage.
- `POST /runs/{id}/loop-schema/approve` resolves the item and fans out in one transaction (a bad
  provider route aborts it and nothing is kept). `POST .../reject` (`{note}`) resolves the item,
  creates nothing, and does not BLOCK the run; a revised schema may then be submitted.
  `GET .../loop-schema` returns the status (`none` if nothing was submitted) and what the approval
  card shows (`plan_view.py`): `schema`, `digest`, `repo` (name, base, checks), `models` per part and
  role in the order they are tried, and `warnings`.
- Approve takes an optional `{digest}`. It is a hash of the plan, repo, base, checks, models and round
  limits; if any of them differs from what was shown, the answer is 409 and nothing starts. The
  dashboard always sends it. Without a body the check is skipped (older dashboards).
- In a repo run, two parts that do not depend on each other may not list the same file
  (`scope_overlap.py`, 409, also when a schematic is frozen), because they would clash when they are merged. Case is
  ignored, as on Windows. A part with no file list is only a warning.
- `POST /action-items/{id}/resolve` on a `schema_needs_approval` item returns 409: an
  approval is decided with approve/reject, never by dismissing the item.
- `requires_approval: false` approves and fans out immediately.
- Fan-out creates one developer task per sub-loop, dependencies first, with
  `payload.{sub_loop_id, goal, depends_on, chain_roles}`. Each task inherits the run's provider;
  fan-out never picks another provider, except from a model list the operator wrote
  (`schematics-and-model-lists.md`).
- A task with `depends_on` is not claimable (worker claim and cloud runner share
  `db.REVIEW_WAITS`) until every task of those sub-loops is done, including their reviews.
- Reviews copy `sub_loop_id`, `goal` and `chain_roles`. `chain_roles` selects the reviewers
  after the developer: `["developer", "contrarian"]` skips the tester. The developer task
  always runs. A reviewer judges the sub-loop's `goal`.
- If a sub-loop exhausts its retries the run is BLOCKED, so nothing claims; `POST
  /runs/{id}/unblock` (JSON body required, `{}` is enough) resumes it. There is no per-sub-loop
  failure isolation.
- `max_attempts` per sub-loop is stored in the schema only; `runs.max_retries` still governs.
- Workers must run a build whose `worker_node.schemas.TaskPayload` accepts these four fields;
  an older worker rejects the task.

## Repo runs and the stop_hook gate (implemented, schema v13)

Code: `coordinator/{repos,gates,gate_models}.py`, `routes/repos.py`; on the worker `repo_task.py`,
`worktrees.py`, `gitops.py`, `edits.py`, `paths.py`, `checks.py`, `proc.py`.

**Registry** (dashboard token): `GET/POST /repos`, `PATCH /repos/{id}` (`allow_cloud_review`),
`DELETE /repos/{id}` (409 once a run uses it). `{name, root_path, url?, default_branch?,
allow_cloud_review?}`. `root_path` is one folder name, looked up by each worker under its own
`WORKER_REPOS_ROOT`; the coordinator never opens it. `url` is a label (https on GitHub, GitLab or
Bitbucket): nothing clones, fetches or pushes.

**A repo run**: `POST /runs` with `repo_id` and `stop_hook_policy`, optionally `base_ref` and
`max_rounds`.

```json
{"topic": "Fix add in calc.py", "repo_id": "<id>", "max_rounds": 3,
 "stop_hook_policy": {"checks": [{"name": "pytest", "required": true, "timeout_seconds": 300}],
                      "allow_test_edits": false}}
```

- Check names: `pytest`, `node-check`, `ruff`, `svg-build`. A policy never holds a command; the worker
  maps each name to fixed arguments. At least one check must be required.
- `max_rounds` is a number of attempts. It caps `max_retries` (the lower limit wins) and shares its
  `failures` counter. `unblock` with `add_retries` raises both.
- Developer tasks run on a local worker only (422 otherwise). A cloud reviewer is a 422 unless
  the repo has `allow_cloud_review`, because reviewing sends the diff to that provider. The same switch lets a cloud planner read files and AGENTS.md (`docs/assistant.md`).
- One task that changes files per sub-loop (409). At most one `depends_on` per sub-loop (409): nothing
  merges branches. A dependent sub-loop starts from the verified commit of the one before.

**Claiming**: a worker lists its repo folders in `POST /tasks/claim` (`repos`), so older workers never
get a repo task. The reply's `repo` has the base, branch, worktree path and policy. The first claim
ties the run to that PC (`runs.repo_node_id`), because the branches exist only there.

**The attempt**: ISOLATE creates the worktree and reports `base_sha` with `/progress` (fixed from then
on). RUN asks the model for whole files, applies them and commits to `wip/`. GOVERN runs the checks and
sends `POST /tasks/{id}/gate` `{node_id, lease_id, head_sha, results}`.

- The coordinator refuses (409) a PASS or WARN verdict, and TRACE or REACH, until every required
  check passed on the current attempt.
- A failed gate ends the attempt like a FAIL: one round is used, and the end of the output becomes
  `payload.critique`. A missing tool, a timeout and "no tests found" are failures.
- Only a verified change is uploaded, as `ckpt/` branch, check results and diff. That is what
  reviewers read, never the model's raw answer.
- A test the run added itself may be corrected, but not deleted without another test in the same answer.
- The model may replace only files it was shown, and may not change existing tests or check settings
  unless `allow_test_edits` is true.
- `gate_results` is append-only (triggers); `GET /runs/{id}/gates` lists it. Output is the last 4000
  characters, redacted.

**File scope** (schema v16, `file_scope.py`): a part's `files` (`brief.files` of a sub-loop) or
`allowed_files` on `POST /tasks` fixes which paths the task may change. It is stored on the task and sent
in the claim reply's `repo`, never in the payload.

- Exact paths, letter case included. New files and new tests must be listed too. The rules above about
  existing tests and check settings still apply. No list means no limit; tasks created before v16 have none.
- The worker checks the answer before it writes anything and the staged diff before it commits, with a
  rename counted as both paths. A violation is a `FAIL` that names the files: it uses one round, becomes
  the next critique, and nothing is committed or run.
- The gate report then needs `changed_files`, which the coordinator checks again. A scoped task without it
  (an older worker) fails the attempt, whatever the checks said.
- The list comes from the worker's own git diff, so this stops a model, not a tampered worker.
- `POST /runs` has no such field: the first task of a plain repo run is not limited.

Limits: this is an allowlist, not a sandbox (see `worker_node/README.md`). A test added by the model
can still be a weak one; that is for the reviewers. If the PC holding a run is gone for good, the run
waits; start a new one.

## Putting the parts together (`combine.py`, `worker_node/merging.py`)
- Approving a repo plan with two or more parts also creates a last developer task, `sub_loop_id: combined`, that depends on all
  of them. It exists from the start, so the run cannot be completed without it. The name is reserved in repo plans.
- The claim reply carries `repo.merges`: the parts' verified commits, in plan order. The PC merges them with git into
  `wip/<run>/combined`. If all of them merge, no model is asked. The result goes through the same gate as any part.
- One reviewer (the tester, else the contrarian; nobody if no part has a reviewer) is asked only whether the parts fit together.
- A conflict, a failing check or the reviewer's `FAIL` goes to the developer model, with the run's normal retry budget. In a
  conflict it gets the files with git's markers, and an answer that leaves a marker is refused. It may change the parts' listed
  files (no limit if a part has no list). Tests that the parts added count as existing tests, so it cannot weaken them.
- A part that depends on several others starts from their merge, made the same way. If that merge conflicts, the run stops and
  the open item names the part and the files: the plan has to change.
- Only workers that report `repo_merge` get a task with merges. Update the worker on the PC if such a task stays queued.
- Publishing offers the combined branch only.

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
| `schema_needs_approval` | a submitted Loop Schema with `requires_approval` waits | run_id | `loop-schema/approve` or `/reject` (dismissing a pending one via `/action-items` is a 409) |
| `retries_exhausted` | a FAIL used up `runs.max_retries` or the review rework budget | task_id | `POST /runs/{id}/unblock`, or dismissed |
| `review_blocked` | a review ended in `BLOCK`; the detail quotes the reviewer | task_id of the review | accepted, `unblock`, or dismissed |
| `repo_setup_suggested` | storage implemented (schema v9); **no producer yet**. Meant for a run with no `repo` that the operator might want bound | run_id | the operator approves or dismisses it |

`repo_setup_suggested` only suggests. Nothing creates a repository without an explicit
operator action, and the coordinator still never runs git.

Schema v9 widened the `CHECK` list on `action_items.trigger`. SQLite cannot alter a
`CHECK`, so `migrate.py` rebuilds the table inside the upgrade transaction: rename, drop the
two indexes (they follow the renamed table), recreate from `schema.sql`, copy every row,
drop the old table. It detects the old shape from the stored DDL, so repeating it is harmless.

Switching compute OFF on purpose is not an offline event. A `BLOCK` verdict does not
open `retries_exhausted` (it is not a spent retry budget); the run is `needs_review` as before.

## Accept anyway (schema v23)

`POST /runs/{id}/accept-review` with `{"task_id", "attempt", "reason"}` (reason 10 to 300 characters) overrules
a reviewer that blocked good work. `GET /runs/{id}` lists what can be accepted in `blocked_reviews` and what was
accepted in `accepted_reviews`. In the dashboard: **Accept anyway** in Alerts, on the map and in DAG & Loops.

- Refused (409) unless the run is BLOCKED, a reviewer really answered `BLOCK`, the attempt is the one named, and
  the reviewed work is done with its checks passed. A `FAIL`, a review without a readable verdict and a refused
  cloud call cannot be accepted.
- The review keeps its `BLOCK` verdict and counts as done; the next reviewer still runs. If another task of the
  run has failed, the run stays BLOCKED.
- If the work is redone later, it is reviewed afresh: an acceptance covers one attempt only.
- The reason is stored in `review_overrides` (append-only) and shown in the run story, `summary.md` and the pull
  request text. Known keys are removed from it first.
- Behind sign-in it needs a passkey. `unblock` still means: run the failed task again.

## OpenRouter `free_only`

`providers.free_only` (default 0, openrouter providers only). When set, a model must end
in `:free` or equal `openrouter/free`. Checked at provider create/update, at task and run
creation (including role routing and runtime `default_model`), again when the cloud
runner executes the task (a violation is a `BLOCK`, no request is sent), and the live
model list is trimmed to allowed ids.

## `DELETE /providers/{id}` response states (implemented)

`200` with a body; `404` for an unknown id (so a second delete is a 404).

```json
{"deleted": true, "runtime_key_cleared": true, "stored_key_deleted": false,
 "env_backed_unchanged": true}
```

- `runtime_key_cleared`: a RAM-only key existed and was dropped (`runtime_keys.clear`,
  also removing any runtime `base_url` / `default_model` for that id).
- `stored_key_deleted`: the removed row held an encrypted key.
- `env_backed_unchanged`: the kind has an env default (`GEMINI_API_KEY` / `GROQ_API_KEY` /
  `OPENROUTER_API_KEY`). That value lives in systemd, so it is untouched, still serves
  other providers of the kind, and returns after a restart. Never report it as deleted.
- The flags are independent: a runtime key over an env default reports both true. All
  false means the provider had no key. No key or hint is ever in the body.

`DELETE /providers/{id}/credentials` stays an idempotent `204`. The dashboard's
"Delete Provider" button shows these states.

## Known quirks

- `POST /runs/{id}/unblock` needs a JSON body even when empty: send `{}`. A bodyless POST
  is a 422 (`UnblockRequest` is a required body parameter). Fields: `note` (<=500
  chars), `add_retries` (0-10). Keep it: callers and tests rely on it.
- Legacy OpenRouter row `05e97c20e7d942388b7ab034aa340bcf` must stay out of automatic
  selection. `routing._row` picks the oldest enabled provider of a `kind` when a task
  names only `preferred_backend`, so an older enabled legacy row would win over
  `39ff5b0917d842cda573f99b9dc89bbe`. Keep it `enabled = 0` (or delete it). There is no
  cross-provider failover today; do not add one before the legacy row is gone.
- `free_only` is per row and defaults to 0. The OpenRouter row is unrestricted until it is
  set with `PATCH /providers/{id}` `{"free_only": true}`; a violation is a `422`.

## Shared pools and provider limits (implemented, schema v10)

`coordinator/limits.py`. State other than `providers.rpm` is in memory and resets on restart.

- Pool caps: a `planner` or `contrarian` task is claimable only while fewer than `cap` leases
  are live on that role, across all runs and nodes, local and cloud. Defaults 1 and 2
  (`POOL_PLANNER_SLOTS`, `POOL_CONTRARIAN_SLOTS`). Checked inside the claim transaction. A full
  pool leaves the task queued: no retry cost, no event, no reroute (a role with a model list moves on after a 429). `planner` is used by
  schematic replies, on the PC or in the cloud.
- `providers.rpm` (1-600, null = per-kind default: gemini 10, groq 30, openrouter 20,
  openai_compat 30; cannot be reset to null once set) bounds requests in a sliding minute. Each real
  HTTP attempt counts, retries included. `reserve()` checks and counts in one step just before each
  request, so the task runner and the planner never share a slot. A task that loses its slot goes
  back to the queue at no cost; a retry that finds none ends as an ordinary outage round.
- A 429 is not retried in-call. The runner pauses the whole provider until `Retry-After`
  (capped at 15 minutes), else 30 s doubling per consecutive 429, and requeues the task with
  `not_before`. A rate limit never increments `tasks.outages`, so it cannot cost a retry or
  BLOCK a run. One success clears the backoff.
- A cooling or full provider is skipped as a whole when claiming, so queued tasks do not probe it
  one by one. Requeue always means the same provider, later: there is no failover, and the legacy
  OpenRouter row `05e97c20e7d942388b7ab034aa340bcf` stays out of automatic selection.
- `GET /limits` (dashboard token): `pools` (cap, in_use) and per-provider `rpm`,
  `requests_in_window`, `cooldown_until`, `consecutive_429`. No keys or response bodies.

## Notifications, the approval panel and presets (implemented, schema v11)

- `notifications` table: `action_opened` / `action_resolved` rows with trigger, run, short detail
  and `read_at`. `actions.open_item` writes one only when a new item opens; every resolve path
  (dismiss, approve/reject, automatic close by a working key or `unblock`) writes one per item it
  closes, and repeating a close writes nothing. Pruned to the newest 500 rows.
- `GET /notifications[?unread=true&limit=]` returns `{unread, items}`. `POST /notifications/{id}/read`
  is an idempotent 204 (404 if unknown). `POST /notifications/read-all` needs a JSON body: `{}`.
- Dashboard, Alerts tab: "Needs you" lists open action items. A pending plan shows its repo, base,
  checks, warnings and each part's files and models (`dashboard/plan-card.js`), with Approve
  and Reject (note); anything else has Dismiss. Notifications are listed below, and the
  tab shows how many items are open. The page polls; nothing streams through the proxy.
- Model choices (browser only): Private, Mixed, Fast (`dashboard/choices.js`).

## Token usage and tokens/sec (implemented, schema v12)

- `POST /tasks/{id}/usage` (worker token, live lease, 204): `{node_id, lease_id, input_tokens,
  output_tokens, duration_seconds, duration_source}`; every count may be null. One row per
  attempt; a repeat is ignored. The coordinator adds backend, provider, model and its own time.
- Ollama: `prompt_eval_count`, `eval_count`, `eval_duration` (`duration_source: "backend"`). If
  `eval_duration` is missing, the worker's time for the whole request is used (`"wall"`).
- `prompt_seconds` (v16, nullable) is `prompt_eval_duration`. It is never part of a rate.
- `last_usage.timing_kind` is `generation` (backend) or `request` (wall). `last_usage.generation_tps` is that
  call's own speed, and null unless the timing is `generation`. `tokens_per_sec` stays the average over the
  last 30 s, idle time included, so it reads lower than `generation_tps`.
  Cloud: `usage.prompt_tokens` / `completion_tokens`, or Gemini `usageMetadata` (thinking tokens
  count as output), timed over the successful HTTP request (`"wall"`), so cloud rates include
  network and prompt time and read lower than the model's own speed.
- `GET /nodes` and `GET /providers` return `tokens_per_sec` and `last_usage`; `GET /limits`
  returns `tokens_per_sec` per provider. A node's figure covers only work it ran itself.
- `null` means no measurable call in the last 30 s. `0.0` means one finished and produced nothing.
- Usage arrives when a generation finishes: a long job reads `null` while running, then shows
  its rate for up to 30 s. Mid-stream reporting is not implemented.
- Deploy the coordinator first. An older worker keeps working. A v16 worker on an older coordinator also
  works, but its usage reports are refused, so rates stay `null` until the coordinator is updated.
