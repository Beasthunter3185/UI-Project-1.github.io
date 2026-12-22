# Long runs and nights

How work goes on when the PC, its network or the worker drops out.

| What happens | What the system does |
|---|---|
| Short network loss, under 60 s | Nothing. The next heartbeat renews the lease. |
| Longer network loss | The lease ends. The model may finish its answer for up to 30 minutes, and the PC uses it when it gets the task again. |
| The worker or PC restarts | With permission on the Nodes tab, compute comes back on by itself. Without it, the PC waits for you. |
| The same task was held at two or more restarts | It waits 1, 2, 4 and up to 15 minutes, so other work goes first. It never fails for this. |
| No usable PC for 10 minutes | Queued PC tasks move to the next entry in their own model list, if that entry may be used. |
| The coordinator restarts | Leases, tasks and permissions are in the database. Keys entered at runtime are not: store them encrypted, or enter them again. |

## What cannot go on without a PC

Repo development. The files, the branches and the checks are on the PC, so no cloud model could
produce a verified change. Those tasks wait. Cloud reviews (with consent), text runs and planning
go on. Another PC with the same repo and base commit takes a run over after 10 minutes, but only
while none of its parts is finished.

`GET /nodes/waiting` and the Nodes tab list what waits and what will move.

## Order of work (`claim_order.py`)

1. Plan replies and file listings.
2. The part in progress: its reviews and rework.
3. A new part, from the run that was served least recently.

## Before a night

1. Approve the plans you want to run. Nothing starts without that.
2. On the Nodes tab, turn compute on, choose the hours and press **Allow**.
3. Give tester and contrarian a list with a cloud entry if they may go on without the PC.
4. Check that Windows will not sleep. The worker prevents sleep when idle, but not a closed lid,
   a manual sleep or an update restart.

## Start the worker at logon (Windows)

Put the start command and its variables in a script outside the repository, readable only by you,
because it holds the token. Then create a task in Task Scheduler:

- Trigger: *At log on* of your user.
- Action: `powershell.exe -File "C:\path\to\start-worker.ps1"`.
- Settings: restart on failure every minute, and do not stop the task after 3 days.

After an update restart Windows waits at the sign-in screen, and an *At log on* task starts only
once you sign in.
