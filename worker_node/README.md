# Worker node

Runs on the secondary PC. It registers with compute **OFF**, and takes tasks only
after the dashboard switches it ON. Needs Python 3.11+, [Ollama](https://ollama.com)
and a copy of this whole repository (it imports `coordinator.models`).

## Coordinator

The coordinator listens on `127.0.0.1` unless told otherwise. On its machine, set
`COORDINATOR_HOST` to that machine's Tailscale IP before starting it, or the
worker cannot connect.

## Environment variables

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `COORDINATOR_URL` | yes | | e.g. `http://100.x.y.z:8000` (Tailscale IP) |
| `WORKER_AUTH_TOKEN` | yes | | Same value as on the coordinator |
| `NODE_ID` | yes | | Unique per PC: letters, digits, `.`, `_`, `-` |
| `OLLAMA_URL` | no | `http://127.0.0.1:11434` | Local Ollama server |
| `OLLAMA_MODEL` | no | `llama3.2` | Used when a task names no model |
| `WORKER_CONTEXT_TOKENS` | no | Ollama's setting | How much the model can hold, prompt and answer together, e.g. `32768`. See "Context size" |
| `WORKER_BACKEND` | no | `ollama` | Backend name reported to the coordinator |
| `HEARTBEAT_SECONDS` | no | `20` | Must be shorter than the lease TTL |
| `LEASE_TTL_SECONDS` | no | `60` | At most 60 |
| `WORKER_REPOS_ROOT` | for repo tasks | | Full path of a folder whose subfolders are git repositories |
| `WORKER_TOOLS_FILE`, `WORKER_TOOL_KEYS` | no | | Tools for repo tasks (`docs/tools.md`); the Worker app sets both |
| `WORKER_ALLOW_CHECKS` | for repo tasks | `0` | `1` lets the stop_hook checks run on this PC. Read "Repo tasks" first |

Use plain HTTP only over Tailscale, which encrypts the traffic.

## Run

From the repository root, in PowerShell:

```powershell
pip install -r worker_node/requirements.txt
ollama pull llama3.2
$env:COORDINATOR_URL = "http://100.x.y.z:8000"
$env:WORKER_AUTH_TOKEN = "<token>"
$env:NODE_ID = "desktop-pc"
$env:OLLAMA_URL = "http://127.0.0.1:11434"
python -m worker_node
```

## Tasks and results

Task payload: `{"prompt": "...", "model": "...", "review": false,
"rework_on_block": false}`; only `prompt` is required.

Output is always saved as `worker_node/output/<task_id>.json`. For a task in a
run it is also uploaded as an artifact under the task's role (`worker` if none),
up to 10 MiB, with three tries. If that fails the task still finishes, with
verdict `WARN`, and is marked in `output/pending/`. While compute is ON the worker
retries pending uploads every heartbeat interval.

Verdicts: an empty answer is `FAIL`. With `"review": true` the model is asked to
end with `VERDICT: PASS|WARN|FAIL|BLOCK`. `FAIL` retries up to the run's
`max_retries`; `BLOCK`, or running out of retries, blocks the run.

A review created with a `parent_task_id` waits for that task, reads its output
from this PC (or downloads it from the coordinator if another PC produced it),
and on `FAIL` sends it back with the critique instead of retrying
itself. `BLOCK` does the same only with `rework_on_block`.

Model connection errors, timeouts and HTTP 5xx are retried with backoff, then the
lease is released without counting a failure. The third release of one task
counts as a `FAIL`.

## Context size

A model holds a limited number of tokens (a token is roughly 3 to 4 characters), shared by the
prompt and its answer. With less than 24 GB of graphics memory Ollama picks only about 4096. Set
`WORKER_CONTEXT_TOKENS` to change it for this PC. More context needs more graphics memory: run
`ollama ps` while a model is loaded, and lower the number if it does not say `100% GPU`.

Nothing is dropped silently. The worker tells Ollama to refuse a prompt that does not fit
(`truncate: false`), and the task then moves to the next entry of its model list, or fails with
`PromptTooLong`. An answer that runs out of room ends there (`shift: false`); in a repo task it is
not applied. Keep Ollama up to date: old versions ignore both settings.

In a repo task the worker shows only as many file contents as fit after the task text, keeping a
quarter of the context for the answer. `python -m worker_node.preflight` checks the setting against
this PC's graphics memory and names the largest size that fits.

## Several models on one PC

A crew file lets a small model sort the tasks, picks how long each model thinks, and gives pictures,
planning, code, reviews and other text to different models, one after another. See `docs/crew.md`.

## Stopping

- **Dashboard OFF:** the coordinator requeues the task at once. The worker learns
  of it at its next heartbeat, so the model may run up to 20 s longer.
- **Ctrl+C:** releases leases and leaves the node OFF.
- **Crash or closed window:** the lease expires after 60 s. The worker starts with compute OFF,
  unless you allowed restarts on the Nodes tab; then its first heartbeat turns it on again.
- **Lost network:** the lease expires after 60 s, but the model may finish its answer for up to
  30 minutes. The text is kept in `output/answers/` and used when the task comes back. No
  repository file is written and no check runs in that time, and the off switch cannot reach
  the PC until the network is back.

While compute is ON the worker asks Windows not to sleep when idle. Starting the worker at logon
is described in `docs/long-runs.md`.

GPU memory is read from `nvidia-smi`, `rocm-smi` or the Windows display driver
registry. If none works, `vram_mb` is reported as null.

## Repo tasks

A run with a `repo_id` changes files. Its tasks go only to a worker that has both
`WORKER_REPOS_ROOT` and `WORKER_ALLOW_CHECKS=1` set, Python 3.12+ and git, and a repository
folder with the registered name.

**`WORKER_ALLOW_CHECKS=1` runs code a model just wrote, under your Windows account.** The checks
are a fixed list, but `pytest` and `svg-build` execute files from the repository. They get no
tokens or keys in their environment and are killed at a time limit, but this is not a sandbox:
such code could read your files or use the network. For real isolation, run the worker as a
separate Windows user that can only reach the repositories.

- Clone the repositories into `WORKER_REPOS_ROOT` yourself. The worker never clones, fetches or
  pushes, and never touches your own checkout or branches.
- Each attempt works in `<WORKER_REPOS_ROOT>/.agent-worktrees/<repo>/<run>/<sub_loop>` and
  removes it afterwards. Results are the branches `wip/<run>/<sub_loop>` and, once verified,
  `ckpt/<run>/<sub_loop>-a<attempt>`. Merge what you want by hand.
- Before it writes, a model may ask to read a file, search for text or list a folder, at most four
  times. It sees only files git tracks in that repo, and it cannot run or change anything this way.
  Results use the model's context: set `WORKER_CONTEXT_TOKENS`, because without it the worker offers
  this only when the prompt is short.
- Tools you installed and switched on for the repo are asked in the same way (`docs/tools.md`).
- A model that answers without the required file blocks is asked once more. An answer that still
  cannot be used stays in `output/rejected/` on this PC.
- `pytest` and `ruff` must be installed for the Python that runs the worker, along with whatever
  the repository's tests import.
