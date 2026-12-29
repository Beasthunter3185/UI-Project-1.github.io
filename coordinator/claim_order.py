"""Which queued task a PC gets next. The PC does one task at a time, so order is everything.

1. Plan replies and file listings: short, and someone is waiting for them.
2. The part already in progress: its reviews and rework, before anything new is opened.
3. A new part, from the run that was served least recently.
A task that has to wait is not claimable, so the PC takes other work instead of standing still.
"""

# SQL, for a tasks row aliased t.
_ASKED = ("(t.run_id IS NULL AND (IFNULL(t.role, '') = 'planner' OR t.repo_id IS NOT NULL "
          "OR EXISTS (SELECT 1 FROM desk_jobs j WHERE j.task_id = t.task_id)))")
# Reading files and the assistant's steps on a PC: no model takes part, so a closed Ollama does not matter.
NO_MODEL = ("(t.run_id IS NULL AND t.role IS NULL AND (t.repo_id IS NOT NULL "
            "OR EXISTS (SELECT 1 FROM desk_jobs j WHERE j.task_id = t.task_id)))")
_STARTED = "(t.attempt > 0 OR t.parent_task_id IS NOT NULL)"
# A task without a run counts as served when it was made, so many of them cannot starve a run.
_SERVED = ("(CASE WHEN t.run_id IS NULL THEN t.created_at ELSE IFNULL("
           "(SELECT MAX(x.claimed_at) FROM tasks x WHERE x.run_id = t.run_id), 0) END)")
# Of several started parts, the one worked on last goes on first.
ORDER = (f"NOT {_ASKED}, NOT {_STARTED}, CASE WHEN {_STARTED} THEN -{_SERVED} ELSE {_SERVED} END, "
         "t.created_at")
# julianday, because older SQLite versions have no fractional unixepoch().
DUE = "IFNULL(t.not_before, 0) <= (julianday('now') - 2440587.5) * 86400.0"
