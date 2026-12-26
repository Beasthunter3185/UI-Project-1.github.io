# Before it starts, and why it stopped (schema v22)

A repo run now tells you, before the first attempt, whether it can pass.

## Baseline
- On a run's first attempt the worker runs the policy's checks once on the untouched start commit and reports them: `POST /tasks/{id}/baseline` (live lease, 204). An older coordinator answers 404 and the worker ignores it.
- Stored in `baselines` (one row per run and commit, the first report is final). Failing test names come from pytest's `FAILED`/`ERROR` lines. A failing baseline never blocks the run; it only warns.
- It costs no attempt (`tasks.failures` stays 0). Retries do not report again.

## Preflight list
`GET /runs/{id}/preflight` (dashboard token) returns items `{id, level, title, detail, names}`: the PC, the start commit, `tests:<check>` and `github`.
- `github` compares the start commit with GitHub's newest commit on the branch (`github_ref.py`): public repos only, no token, 5 s timeout, cached 60 s. Any error means no item. Pinned-commit runs are not compared.

## Why it stopped
`dashboard/story.js` (pure) turns a blocked run into one sentence and a next step: tests that already failed before any change, a refused answer, new failing tests, or a generic reason. `briefing.js` draws it above the parts on DAG & Loops. Attempts are counted as failures plus the running or passed one. The reviewer feedback and check output are shown in full, folded.

The commands that check a PC or the whole setup, and the full step-by-step story of a run, are in
`docs/preflight-and-run-story.md`.
