# Run everything on one PC (localhost)

This starts a private copy of the system on your own PC: coordinator, worker and dashboard. It uses
its own folder, database and tokens, so it never touches the live server or your normal checkout.

| Part | Address | Terminal |
|---|---|---|
| Coordinator | `http://127.0.0.1:8000` | 1 |
| Worker (runs Ollama models) | connects to the coordinator | 2 |
| Dashboard | `http://127.0.0.1:8081` | 3 |

The dashboard uses port 8081 because your live dashboard already uses 8080.

You need Windows PowerShell, git, [Ollama](https://ollama.com) (running) and Python 3.11 or newer
(3.12 or newer for repo tasks).

## 1. Set up once

Make a separate copy and install the packages. `coordinator` and `worker_node` share one environment:

```powershell
cd "$HOME\Desktop"
git clone https://github.com/Beasthunter3185/UI-Project-1.github.io.git "UI Project Local"
cd "UI Project Local"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r coordinator\requirements.txt -r worker_node\requirements.txt
ollama pull llama3.2
```

Create the settings. This makes two new random tokens and writes `.env.local.ps1` and
`dashboard\dashboard_config.json`. Git ignores both files; keep them private.

```powershell
$w = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
$d = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
@"
`$env:WORKER_AUTH_TOKEN = "$w"
`$env:DASHBOARD_AUTH_TOKEN = "$d"
`$env:COORDINATOR_HOST = "127.0.0.1"
`$env:COORDINATOR_PORT = "8000"
`$env:COORDINATOR_URL = "http://127.0.0.1:8000"
`$env:NODE_ID = "local-pc"
`$env:OLLAMA_URL = "http://127.0.0.1:11434"
`$env:OLLAMA_MODEL = "llama3.2"
"@ | Set-Content -Encoding ascii .env.local.ps1
@"
{
  "coordinator_url": "http://127.0.0.1:8000",
  "auth_header": "Authorization",
  "auth_value": "Bearer $d",
  "listen_host": "127.0.0.1",
  "listen_port": 8081,
  "poll_interval_ms": 4000,
  "ollama_url": "http://127.0.0.1:11434"
}
"@ | Set-Content -Encoding ascii dashboard\dashboard_config.json
```

Keep `-Encoding ascii`: the dashboard cannot read the file if PowerShell adds a byte-order mark.

## 2. Start it

Open three PowerShell windows. The first two lines are the same in each; they load the settings for
that window only.

**Terminal 1: coordinator**

```powershell
cd "$HOME\Desktop\UI Project Local"
Set-ExecutionPolicy -Scope Process Bypass -Force; . .\.env.local.ps1
.\.venv\Scripts\python.exe -m coordinator.main
```

Wait for `Uvicorn running on http://127.0.0.1:8000`. The first start creates `coordinator\state.db`.

**Terminal 2: worker**

```powershell
cd "$HOME\Desktop\UI Project Local"
Set-ExecutionPolicy -Scope Process Bypass -Force; . .\.env.local.ps1
.\.venv\Scripts\python.exe -m worker_node
```

**Terminal 3: dashboard**

```powershell
cd "$HOME\Desktop\UI Project Local"
Set-ExecutionPolicy -Scope Process Bypass -Force; . .\.env.local.ps1
.\.venv\Scripts\python.exe dashboard\server.py
```

Open <http://127.0.0.1:8081>.

## 3. Let the worker take tasks

A new worker may do nothing until you approve its roles and switch it on. Roles are approved once; the
dashboard has no button for it yet. In a fourth window:

```powershell
cd "$HOME\Desktop\UI Project Local"
Set-ExecutionPolicy -Scope Process Bypass -Force; . .\.env.local.ps1
$h = @{ Authorization = "Bearer $env:DASHBOARD_AUTH_TOKEN" }
Invoke-RestMethod -Method Patch "http://127.0.0.1:8000/nodes/local-pc/roles" -Headers $h -ContentType "application/json" -Body '{"roles": ["developer", "tester", "contrarian"]}'
```

Then open the **Nodes & Tok/s** tab and press **Turn compute on**. The worker always starts switched
off, so do this after every worker restart.

## 4. Try it

In the **Build** tab, type a small task and press **Start now**. Without saved models it runs on your PC only. The worker
notices it is switched on at its next heartbeat, so the first task can take up to 20 seconds to start.

Results are under **DAG & Loops**, and as files in `runs\`.

## Cloud providers (optional)

Local models need no key. To use a cloud provider, open **Settings > Provider keys**. Keys entered there
are kept in memory and lost when the coordinator stops. To keep one, add a line to `.env.local.ps1` and
restart the coordinator, then add the provider in the dashboard without a key:

```powershell
$env:GEMINI_API_KEY = "<key>"      # or GROQ_API_KEY, OPENROUTER_API_KEY
```

## Repo tasks (optional)

`WORKER_ALLOW_CHECKS=1` runs code that a model wrote, under your Windows account, without a sandbox.
Read "Repo tasks" in `worker_node/README.md` first. Then add these lines to `.env.local.ps1`, using a
folder that holds the git repositories, and restart the worker:

```powershell
$env:WORKER_REPOS_ROOT = "C:\path\to\repos"
$env:WORKER_ALLOW_CHECKS = "1"
```

## Sign-in and the Windows app (optional)

On one PC you don't need sign-in. To use the dashboard from several devices, see `docs/sign-in.md`.
`CommandCenter.exe` also opens a local dashboard: enter `http://127.0.0.1:8081`.

## GitHub (optional)

To publish finished repo work as a branch with a draft pull request, see `docs/github-publishing.md`.

## Stop, update, reset

- **Stop:** press Ctrl+C in each window, worker first so it gives its tasks back.
- **Update:** stop everything, run `git pull`, repeat the `pip install` line, and start again. The
  database upgrades itself when the coordinator starts.
- **Reset:** stop everything, then delete `coordinator\state.db*` and `runs\` in **UI Project Local**.
  This removes that copy's runs and settings for good, so check the folder name first.

## If something is wrong

| What you see | What to do |
|---|---|
| `WORKER_AUTH_TOKEN must be set` or `config error` | Load the settings in that window: `. .\.env.local.ps1` |
| `running scripts is disabled` | Run the `Set-ExecutionPolicy` line; it affects only that window |
| Dashboard says it cannot reach the coordinator | Terminal 1 must be running, on the port in `dashboard_config.json` |
| 401 errors | The tokens differ. Run the "Create the settings" block again and restart all three |
| Port already in use | Change `COORDINATOR_PORT`, `COORDINATOR_URL` and `coordinator_url` together, or `listen_port` for the dashboard |
| Tasks stay queued | Check that the node is online, its compute is on and its roles are approved |
| `model ... not found` | Run `ollama pull <model>`, or choose an installed one (`ollama list`) |
