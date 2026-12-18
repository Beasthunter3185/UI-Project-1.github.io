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
| `HEARTBEAT_SECONDS` | no | `20` | Must be shorter than the lease TTL |
| `LEASE_TTL_SECONDS` | no | `60` | At most 60 |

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

Task payload: `{"prompt": "...", "model": "..."}`, where `model` is optional.
Output is saved on this PC as `worker_node/output/<task_id>.json`. It is not sent
to the coordinator, and a task can show as failed or be re-run even though a file
exists (for example if the lease is lost after the model finishes).

## Stopping

- **Dashboard OFF:** the coordinator requeues the task at once. The worker learns
  of it at its next heartbeat, so the model may run up to 20 s longer.
- **Ctrl+C:** releases leases and leaves the node OFF.
- **Crash, closed window or lost network:** the lease expires after 60 s.

Only NVIDIA GPUs are detected in the hardware profile.
