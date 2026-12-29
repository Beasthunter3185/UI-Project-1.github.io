# Schematics, model lists and settings (schema v14, local planning v16, Plan tab v17, several repos v18)

## Model lists (`hierarchy.py`, `role_models.py`)

A list holds up to 5 entries `{provider_id, model?}`, best first. `provider_id: "ollama"` is the
PC. Without `model` the provider's (or worker's) default is used.

Where a task's list comes from, first match wins:

1. The task's own route (`provider_id`, `preferred_backend` or `payload.model`): no list, never moved.
2. `role_models` of its sub-loop in the loop schema.
3. `role_models` of the run (`POST /runs`). A role may be in `role_models` or `role_routing`, not both.
4. The saved list (`PATCH /config`), copied onto the run when it is created, and only if the request
   names no provider or backend. Changing the settings later does not change existing runs.

A new task starts at the first entry that can run now. An `ollama` entry counts as ready when a
worker is online, switched on and approved for the role. If none is ready, the first one that
could run later is used and the task waits.

| What happened | With a list | At the end of the list, or without one |
|---|---|---|
| HTTP 4xx (retired model, bad request) | next entry | the run blocks |
| HTTP 429, or the provider is cooling down | next entry that is ready | waits for the cooldown |
| 5xx or timeout after 3 tries | next entry that is ready | deferred; every third round costs a retry |
| Empty answer, or a review cut off before its verdict | next entry | counts as a failed attempt |
| Key lost, provider disabled, role removed | next entry | the task is held |
| Worker reports `POST /tasks/{id}/fail` | next entry | counts as a failed attempt |
| At the per-minute request limit | waits | waits |
| Reviewer says FAIL | same list, from the top, on the next attempt | rework |

Moving costs no retry. It is recorded as a `task.model_changed` event with models and a short reason.
A task already queued for the PC stays there if the PC goes offline.

Lists refuse disabled providers, roles outside `allowed_roles`, and any OpenRouter model that is not
free, even on a provider without `free_only`. Repo rules hold per entry: developer work stays on the
PC, and cloud reviewers need `allow_cloud_review` (Settings > GitHub, "Cloud models may read this repo's code").

## Trying a model (`model_check.py`, schema v25)
- `POST /providers/{id}/try` (`{"model": "..."}`, or `{}` for the default) starts a check in the background and answers 202;
  `GET /model-checks` lists the results. Dashboard token; with sign-in on, starting one needs a passkey. It also works for a
  disabled provider. OpenRouter models must be free. One check per provider at a time.
- The prompts are fixed (`model_check_prompts.py`) and go through `prompting.build_prompt`, `provider_client.complete` and
  `prompting.judge`, like a real review. Correct code must get PASS or WARN and a planted bug FAIL; then up to three longer
  reviews (about 61,000, 25,000 and 11,000 characters, largest first) find out how much it reads. Their bug is near the
  start, where a prompt that is cut off loses it. The longer ones never fail a model.
- Every request takes a slot from `ProviderLimits`. A 429, an outage or a refused key says nothing about the model: the check
  ends `unfinished` (kept in memory) and an earlier result stays.
- `model_checks` holds results only, never a prompt, an answer or a key. A result counts only for the `base_url` it was made at.
- `PATCH /config` warns about reviewers (tester, contrarian, critic) that failed or were not tried. Routing does not use the results.

## The day's allowance and taking turns (`allowance.py`, `hierarchy.py`, schema v26)
- Every cloud request is counted per provider and hour (`provider_hours`) where it takes its slot, so planning, model tests and
  retries count too. The counts live in memory and are written every few seconds. `token_usage` is not used for this.
- `PATCH /providers/{id}` takes `daily_requests` and `daily_tokens` (0: no limit). A day is the last 24 hours. A provider that is
  used up is treated like one that is cooling down: tasks move down their list or wait, at no retry cost.
- `take_turns` (`PATCH /config`, `POST /runs`; `tester` and `contrarian` only) shares out that role's list: a part goes to the
  entry with the largest share of its day left, the PC last. Queued work counts, so runs that start together spread out. A
  provider without a limit is compared against an assumed one, only for sharing. The part keeps its reviewer over all attempts.
  If it cannot answer, the task moves to an entry not tried in this attempt (`tasks.tried`).
- A review longer than its model could read in its test (step 5) moves to one with room; the PC always counts as having room. If
  none has room it is sent whole, and the run's story says so.
- `take_turns` is on the approval card and in its digest.

## Cloud answers (`provider_client.py`, `prompting.py`)

- Output limits: Gemini 16384, OpenRouter 8192, others 4096 tokens. Thinking counts against them.
  Groq stays at 4096 because its free tier counts the limit against a per-minute token budget.
- A review cut off before its verdict fails and is tried again. A cut-off developer answer is `WARN`.
- The verdict is read from the last line and may be decorated (`**Verdict:** FAIL.`, or just `FAIL`).
  A complete review with no verdict is still `WARN`.
- OpenRouter can report an error inside an HTTP 200. Its code is treated like the HTTP status.

## Settings (`app_config.py`, `GET/PATCH /config`, dashboard token)

- `settings`: `role_models` (developer, tester, contrarian, planner, critic, assistant, assistant_planner), `default_max_rounds`,
  `allowed_checks`, `default_checks`, `dot_hold_seconds`, `dot_decay_seconds` (stored; the Stage does
  not read them yet). PATCH changes only the fields sent; an empty list clears a role.
- `facts` are read-only and say where a thing is set, for example `WORKER_ALLOW_CHECKS=1` on the PC.
- `providers` shows a key's source, never the key, a hint or a URL. Error replies do not quote input.
- `allowed_checks` can only narrow the built-in checks, for every new repo run.

## Schematics (`schematics.py`, `schematic_planner.py`, `/schematics`, dashboard token)

`open -> frozen -> handed_off`; `archive` works from any state, and `restore` goes back to it
(`plan_library.py`; `archived_from`, schema v24). Neither touches a run.

| Call | Effect |
|---|---|
| `POST /schematics` | `{title, repo_id?, allow_cloud?}` |
| `POST .../messages` | stores a turn; nothing is sent to a model |
| `PUT .../draft` | `{base_version, draft}`; 409 if someone saved in between |
| `POST .../generate` | `{mode: chat, draft or critique}`; 202, then poll the session |
| `POST .../freeze` | `{version, accept_open_questions?}`; returns the task specs |
| `POST .../hand-off` | creates a run that holds the plan as `schema_needs_approval` |
| `POST .../reopen` | a frozen plan, or one rejected in Alerts, can be edited again |

- A part has `id, goal, files, invariants, risks, checks, depends_on, roles, role_models`. Files,
  invariants and risks become the sub-loop's `brief`, which is added to the developer's and the
  reviewers' prompts. In a repo run the file list is also a hard limit ("File scope" in
  `loop-schema-and-checkpoints.md`), so list new files and new tests too. Without a repo it is advice.
- No task, lease or worktree exists until the plan is approved in Alerts. The stop_hook gate applies as usual.
- Replies come from the saved `planner` list (`critic` for critiques, else `planner`), tried from the
  top. The model sees the chat, the draft, file names, and
  what it asked to see in the repo if that is allowed (`docs/assistant.md`).
- If the repo does not allow cloud reviewers and the session lacks `allow_cloud`, cloud entries are
  skipped. An `ollama` entry may still answer; such a chat never falls through to the cloud.
- Replies fill a planner slot. A restart fails a reply a cloud provider was writing; the PC carries on.
- Each message shows who answered (`provider_id`, `model`, `node_id`) and `fallbacks`: the entries passed
  over, each with a short reason.
- Known keys and key-shaped text are redacted before anything is stored. Messages and drafts are append-only.

- Each message also has `draft_version` (the plan version it wrote) and `dropped_chars` (old chat that did not
  fit in the prompt; null if unknown). A draft has `message_id`, null if you saved it. In the prompt, a reply
  that wrote a plan is one short line, because the plan itself is already there.
- `GET .../drafts/{version}` returns an earlier version. Saving it again is how to go back.

### Repos, file names and model suggestions (`sources.py`, `repo_listing.py`, `model_options.py`, `handoff.py`)

- A plan can cover several repos: `POST .../sources` `{repo_id, base_ref?, allow_cloud?}`, `PATCH .../sources/{repo_id}`
  `{base_ref}`. With more than one, every part names its repo in `source`, and `depends_on` stays inside one repo.
  A source is never removed, because the chat may already be about it; one that no part uses makes no run.
- One repo without cloud consent keeps the whole chat on the PC. Consent is per repo and fixed when it is added.
- `POST .../sources/{repo_id}/listing` queues a task without a run. A worker with that repo answers
  `POST /tasks/{id}/listing` with `git ls-tree` names at one commit, at most 5000, and `AGENTS.md`; no other contents. The worker
  must offer the repo, so it needs `WORKER_REPOS_ROOT` and `WORKER_ALLOW_CHECKS=1`. Older workers never get the task.
- `file_marks` on the session says for each listed file `exists`, `new` or `unknown` (no listing, or it was cut
  off). The approval card names new files too. Names use at most a quarter of a prompt and only spare room.
- When a plan is written, the model gets codes (`m1`, `m2`) for models that pass `hierarchy.check` for that role in
  every repo of the plan. Other codes are dropped. `suggestions` on the message does nothing until you press Use it.
- Hand-off creates one run per repo, each with its own approval. Adding a
  repo and freezing the plan ask for its file names by themselves. A run starts from the commit of a reading made
  after the freeze and at most 10 minutes old, so new commits count; without one the PC takes the newest commit of
  `base_ref` as it starts. If one run is refused, the others stay, and handing off again makes only the missing
  ones. The plan can be edited again only when every run of it was rejected.

### The Plan tab (`dashboard/plan-*.js`)

- The bar at the top shows where the plan stands (**Describe, Parts, Check, Approve**) and one main button for what
  comes next (`plan-steps.js`). When a button cannot be pressed, the text next to it says why. **Check the plan** is
  `freeze` in the API; handing off is a separate press, so warnings are seen in between. Approving stays in Alerts.
- A new plan starts with one empty part, which is no version until it is saved. In a repo a new part has your saved
  default checks ticked, else `pytest`. Take that away if the repo has no Python tests, because it fails without any.
- Start a plan with a title and, if wanted, a repo. For a repo that does not allow cloud reviewers there is a
  switch to let cloud models read this chat. It is off by default and fixed once the plan is created. A plan
  without a repo has no such limit: any model in the list may read it, and the page says so.
- Send, Write the plan and Critique the plan send whatever is typed first, then ask for one reply. Each reply
  shows who answered, which models were skipped and why, and how much old chat was left out.
- The form is never redrawn while it has unsaved changes. If a newer version appears meanwhile, a note says so:
  save to replace it, or discard to see it. Checking needs a saved plan.
- Unsaved changes and the open plan survive a reload of the page, in the same browser tab only. They are gone when the
  tab closes, because a plan can be about a private repo.
- Parts can be duplicated, moved and removed; **Undo** puts back the last removed one and what waited for it. In a repo
  plan a duplicate starts after its original, because two parts side by side may not change the same file.
- **Versions** lists every saved version. **Look at it** changes nothing; **Bring it back** saves it as a new version.
- **Rename** works only while the plan is being edited: the agents are told the title, so it is part of what you check.
- **Copy as a new plan** takes the newest version, the repos and their start branches. The chat and the permission for
  cloud models are not copied.
- Hand-off uses the model lists saved under **Settings > Models**, or one of the three choices for this run. It waits in Alerts as before.
- The planner and critic lists are edited here (`PATCH /config`); an empty critic list means the planner's.

### Planning on Ollama (`schematic_local.py`)

- An `ollama` entry becomes a local task with role `planner` and no run. The PC must be online, switched
  on and approved for `planner` (also for critiques). The usual lease and compute rules apply.
- The worker sends `POST /tasks/{id}/reply` `{node_id, lease_id, text, model, truncated}` (live lease),
  which ends the task and the message together. It can only add text or a draft version: freeze, hand-off
  and the approval in Alerts are unchanged.
- An error, an empty or cut-off draft, or a PC that goes offline moves on to the next entry. If none is
  left the message fails. An older worker that never replies counts as an error.
- Ollama's `-cloud` models run on Ollama's servers, so they are refused for every role, not only for
  planning: by the coordinator (`routing.resolve`) and again by the worker, whose own default model the
  coordinator cannot see.
- `prompt_budget.py` limits the whole prompt: 8000 characters on the PC, because Ollama silently drops the
  start of a longer one, and 120,000 in the cloud with at most 24,000 of chat. Only the oldest chat is cut,
  and the model is told so. A plan too large for an entry moves on to the next one.
