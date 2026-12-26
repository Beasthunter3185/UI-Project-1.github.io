# Preflight commands and the run story

The list the dashboard shows for one repo run ("Before it starts") is in `docs/preflight.md`.

Phase 1 of making the command center easier to trust: check everything **before** a run, and
read what happened **after** (or during) one, in plain words.

## Preflight: is everything ready?

Two read-only commands. Neither registers a PC, turns compute on or changes any setting, and
neither prints a token or key. Each line is `PASS`, `WARN`, `FAIL` or `SKIP`, and every warning
or failure says what to do about it. The exit code is 1 if anything failed (warnings are fine).

### On each PC

From the repository root, with the same environment variables the worker uses:

```powershell
python -m worker_node.preflight
python -m worker_node.preflight --app    # a PC set up with the worker app: uses its saved settings
```

It checks:

| Check | What it means |
|---|---|
| Settings | Every required setting is there (names only are shown, never values). |
| Coordinator | `COORDINATOR_URL` answers and really is the coordinator. |
| Worker token | The coordinator accepts this PC's token (asked with a request that can only answer "not found"). |
| Ollama | Ollama answers at `OLLAMA_URL`, and which version it is. |
| Model | `OLLAMA_MODEL` is installed, and is not an Ollama `-cloud` model. |
| Context window | `WORKER_CONTEXT_TOKENS`, and whether the model plus its window fit in graphics memory. If not, it names the largest window that fits. |
| Repo folder / Repo tasks | Only when `WORKER_REPOS_ROOT` is set: the git repos in it, and git, pytest and ruff. |

Example (the numbers are from a test with a stand-in Ollama):

```text
Preflight for this PC

PASS  Settings        Node laptop; the worker token is set (not shown).
PASS  Coordinator     Reached http://100.x.y.z:8000.
PASS  Worker token    The coordinator accepts it.
PASS  Ollama          Reached http://127.0.0.1:11434, version 0.16.0, 1 model(s) installed.
PASS  Model           llama3.2 is installed (2,048 MB).
WARN  Context window  llama3.2:latest with 131,072 tokens needs about 17,152 MB, more than the
                      16,303 MB card, so Ollama will run part of it on the CPU, much more slowly.
                      -> Set WORKER_CONTEXT_TOKENS to 122,880 or less, or use a smaller model.
SKIP  Repo tasks      Off: WORKER_REPOS_ROOT is not set, so this PC takes no repo runs.

Ready, with care: 1 warning.
```

### For the whole setup, or one run

Anywhere that can reach the coordinator (the VM itself is simplest), with the dashboard token:

```bash
export DASHBOARD_AUTH_TOKEN=...            # never printed
export COORDINATOR_URL=http://127.0.0.1:8000
python -m coordinator.setup_check            # PCs, cloud providers, "needs you" items
python -m coordinator.setup_check --run RUN_ID   # also: can something take each queued task?
```

It reports each PC (offline, online but OFF, no approved role, or ready), each enabled cloud
provider and whether it has a key, open items on the Alerts tab, and fails when nothing at all
can do work. With `--run` it says, for every queued task, whether some PC or cloud model can take
it, and if not, why (for example "no PC that is online and ON has the tester role approved").

Both accept `--json` for programs.

## The context size

The `Context window` line checks `WORKER_CONTEXT_TOKENS` (**Context in tokens** in the Worker app).
Without it Ollama picks about 4,096 tokens on cards under 24 GB, and the worker refuses prompts that
do not fit. For repo tasks the worker shows only as many file contents as fit after the task text,
keeping a quarter of the context (at least 2,048 tokens) for the answer. See "Context size" in
`worker_node/README.md`.

## The run story: what happened?

Every run now has a story, built from what the coordinator already records (no new table, so it
also works for older runs):

- **Dashboard:** DAG & Loops tab, under the run's title: the headline, what to do next (a
  stopped run shows the "Why it stopped" card instead, `docs/preflight.md`), and
  "Every step" to open the full list.
- **Files:** the "Run story" section at the top of the run's `summary.md`.
- **API:** `GET /runs/{run_id}/story` (dashboard token).
- **Terminal:** `python -m coordinator.run_story_cli RUN_ID` (same environment as the preflight).

The headline says one of: finished; stopped at which step, on which PC or model, at which
attempt, and why; working (who is on which step); or waiting for a PC or model. Each step says
when, who (a PC's name, `cloud (label)`, `coordinator` or `you`) and what, in order:

```text
Stopped at the developer step (attempt 2 on pc): stop_hook: pytest failed
Next: Fix the cause, then Unblock the run (you can add retries).

07:31:02    you: Started the run: Fix add in calc.py
07:31:02    coordinator: Queued the developer step: Fix add in calc.py
07:31:04    pc: Picked up the developer step (attempt 1)
07:31:05    pc: Started work on the developer step
07:31:40    pc: Checking the developer step's result
07:31:42  x coordinator: Automatic checks failed: pytest failed
07:31:42  x pc: The developer step's result: FAIL (stop_hook: pytest failed)
07:31:42  ! pc: The developer step went back in the queue: the attempt failed and it will be tried again
...
07:32:30  ! coordinator: Needs you: a task used up its retries
07:32:30  x coordinator: The run is BLOCKED
```

`+` done, `!` warning, `x` problem. The story also lists each model call's tokens and speed.

Reasons in the story can quote a model or a check, so they are treated as data: one line, at
most 300 characters, escaped in `summary.md` and shown with `textContent` in the dashboard.
