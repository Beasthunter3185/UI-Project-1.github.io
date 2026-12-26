# Next features, ready to start

Plans for the four "Next Objectives" in `CLAUDE.md`, checked against the code on 2026-12-26 (schema v22).
**Nothing here is built yet.** Each step gets its own branch, so you can try it, debug it and accept it
before the next one starts.

| Step | Feature | Size | Start it by saying |
|---|---|---|---|
| 0 | Try the combined version | testing only | "Step 0: here is what I found" |
| 1 | Reviews that block over a guess | medium | "Start step 1" |
| 2 | Remove a PC, finished properly | small | "Start step 2" |
| 3 | Less clutter | medium | "Start step 3" |
| 4a | Plan tab: versions, copy, restore | medium | "Start step 4a" |
| 4b | Plan tab: guided steps | medium | "Start step 4b" |

"Start step N" accepts the defaults under **Your decisions**. To change one, say so in the same message, for
example "Start step 3, but show 20 finished runs".

The order puts reviews first because a wrong BLOCK stops every later test run. Steps 2 and 3 do not depend
on each other. 4b builds on 4a.

## How each step goes
1. Branch from the last accepted step.
2. Build it, run all tests, and try it with a stand-in model as was done for `test/all-new-features`.
3. You try the "Try it" list on your PC, in the separate copy (`docs/run-on-localhost.md`).
4. We fix what you find. Then you decide whether it goes into `main`.

Back up `state.db` before any version reaches the live coordinator: a newer database does not go back.

**When something goes wrong, send:** the step and which line of "Try it", what you saw, and the output of
`python -m coordinator.run_story_cli RUN_ID` (or `python -m worker_node.preflight` for a PC problem). For the
dashboard, add a screenshot. Never send tokens or `.env.local.ps1`.

---

## Step 0. Try the combined version
Branch `test/all-new-features`. These could not be tested in the cloud, so they come first:

- [ ] A run with a real Ollama model, `WORKER_CONTEXT_TOKENS=16384`; `ollama ps` says 100% GPU.
- [ ] A repo run that finishes, and its story on **DAG & Loops**.
- [ ] The Worker app: pair, pause, restart.
- [ ] A folder saved with the picker (Chrome or Edge), and a documentation lookup.
- [ ] Publishing to a test repo.
- [ ] Sign-in with a passkey, on the phone too.

Fix what fails here before step 1.

---

## Step 1. Reviews that block over a guess

**Already there:** each verdict is explained to the reviewer (`prompting.py`), and the contrarian may fail work
only for a real fault. **Still missing:**
- BLOCK may still be used for "missing information", which invites a guess.
- When a reviewer blocks, you get no alert and no "Needs you" item. Only the run itself says BLOCKED.
- Unblock runs the review again, so the same guess can block again. You cannot overrule it.

**You get:** BLOCK only for a concrete problem the reviewer can name, an alert when it happens, and an
**Accept anyway** button that asks for a written reason and your passkey.

**Build:**
1. `prompting.py`: a doubt or an unclear request is WARN. BLOCK must name the exact conflict or danger.
2. `POST /runs/{id}/accept-review` with `task_id` and `reason` (10 to 500 characters). Allowed only when the run
   is BLOCKED, the task is a review that ended in BLOCK, and the reviewed work is done with its checks passed.
3. New append-only table `review_overrides` (schema v23). The review keeps its BLOCK verdict and is marked
   done, then the next reviewer is queued. `chain.on_done` refuses a BLOCK today, so this needs its own path.
4. Show the reason in the run story, `summary.md` and the pull request text (`publish._body`). It is redacted
   like other text, and the box says that it becomes public in a public repo.
5. A notification when a review blocks, and the button in **DAG & Loops** and in the Alerts list of blocked runs.
6. Leave the route out of `_FREE`, so it needs a passkey, with a test for that.

**Rule change to approve:** `CLAUDE.md` says only `unblock` leaves BLOCKED. This adds a second way out, for a
reviewer's BLOCK only. Failed checks can never be accepted: `gates.require_passed` stays as it is.

**Your decisions (default first):**
- Accept only a BLOCK, not work that a reviewer failed until the retries ran out. *Or both.*
- The next reviewer still runs after you accept. *Or accepting ends all reviews of that part.*

**Try it:**
- [ ] "Fix add in calc.py", where `add` subtracts: the contrarian does not block it over a guess.
- [ ] A review that blocks: an alert appears, and Accept anyway asks for a reason and the passkey.
- [ ] After accepting, the run goes on, and the reason is in the story and in the pull request.
- [ ] A run whose tests failed has no Accept anyway button.

---

## Step 2. Remove a PC, finished properly

**Already there:** **Remove** under a PC that is offline or shut out. It withdraws access (shared token too),
hides the PC and keeps its history, and it needs a passkey. **Still missing:**
- A PC can be removed while an unfinished repo run is tied to it. Tested: the run then waits for a PC that is gone.
- There is no "Removed PCs" list and no restore.
- The tools list (`tools.offered`) still reads PCs that were removed.

**You get:** a refusal that names the run in the way, a **Removed PCs** list with **Restore**, and removed PCs gone
everywhere.

**Build:**
1. `enroll.remove`: refuse while the PC holds a lease or an unfinished, not removed run has it as
   `repo_node_id`. Name the runs.
2. `GET /nodes?removed=true` and `POST /nodes/{id}/restore`. Restore shows the PC again as shut out; it
   works again only after a new pairing.
3. One shared filter for "PCs that count", used in `tools.py`, `hierarchy.py`, `reassign.py` and `preflight.py`,
   with a test that a removed PC shows up in none of them.
4. Close that PC's "went offline" items when it is removed.
5. No database change: the existing mark in `node_tokens` is enough.

**Your decisions (default first):**
- A tied run blocks removal; you remove or finish that run first. *Or offer to remove both at once.*

**Try it:**
- [ ] Remove an old PC: gone from Stage, Nodes and the tools list, but old runs still name it.
- [ ] Start its worker again: it is refused.
- [ ] Try a PC with an unfinished repo run: refused, and the run is named.
- [ ] Restore it, pair it again, and turn compute on.

---

## Step 3. Less clutter

**Already there:** blocked runs have their own list, publish requests can be tidied, and older attempts are folded.
**Still missing:** the run list shows the newest 15 whatever their state, so an older running run can drop
out of it. Notifications show 50 and removed runs 200, with no "more".

**You get:** short lists that say how many more there are, and never hide something that needs you.

**Build:**
1. Display limits in `app_config.Settings`, editable on **Deploy**. They never delete anything.
2. `GET /runs` answers "running, blocked or waiting" and "finished" separately, with totals, so an active run is
   always listed.
3. One small **Show N more** helper for runs, removed runs, notifications, publish requests and PCs.
4. A failed publish request stays visible until the same work is published.
5. PCs offline for 7 days are folded. The Stage shows PCs seen in the last 24 hours or holding work.
6. Runs with no activity for 3 days are marked **stale**, with a Remove button. A plan that waits for your approval
   also counts as `open`, so it must not be marked.
7. `index.html` is at its 250-line limit, so new parts are drawn from a new script.

**Starting values:** notifications unread plus 7 days, at most 20 read ones; finished runs 14 days, at most 10;
publish requests 5; removed runs 20 per page.

**Your decisions (default first):**
- The limits are the same on all devices. *Or set per device.*

**Try it:**
- [ ] With more than 10 finished runs: 10 are listed and "Show N more" gives the right number.
- [ ] An old run that is still running or blocked stays in the list.
- [ ] More than 20 unread notifications: all of them are visible.
- [ ] All lists on the phone.

---

## Step 4a. Plan tab: versions, copy, restore

**Already there:** adding and removing parts, and going back one version. **Still missing:**
- Archiving is final.
- Archived plans count toward the 50 the list loads. Tested: with 51 archived plans, an active one disappears.
- No rename, copy, duplicate, reorder or undo. Unsaved edits are lost when the page reloads.

**Build:**
1. Fix the list first: filter archived plans on the server (`GET /schematics?archived=`).
2. An **Archived** list with restore. A restored plan returns to where it was: handed off, frozen or open.
3. `PATCH /schematics/{id}` to rename, and `POST /schematics/{id}/copy`. A copy takes the newest plan and its
   repos, not the chat, and never the permission for cloud models to read it.
4. A list of versions. **Bring back** saves an old one as a new version; drafts stay append-only.
5. Parts: duplicate, move up or down, and undo after removing.
6. Unsaved edits are kept in the browser. A newer version on the server still shows today's warning.
7. `plan-draft.js` is at 222 lines, so parts and versions get their own scripts.

**Your decisions (default first):**
- Unsaved edits survive a reload but are gone when the tab closes, because a plan can be about a private repo.
  *Or keep them on that device until saved.*

**Try it:**
- [ ] Edit, reload: the edits are still there. Remove a part, then undo.
- [ ] Archive a plan and restore it. Copy one that uses a private repo: its chat stays on your PC.
- [ ] Bring back version 1 of a plan that has 3 versions: it becomes version 4.

---

## Step 4b. Plan tab: guided steps

**Build:**
1. A line of steps, **Describe, Parts, Check, Approve**, worked out from the plan's state, with one main button for
   the next step.
2. A reason next to every disabled button, for example "Save your changes first".
3. A new plan starts with one empty part.
4. For a repo, file names are read by themselves, once per repo, and `pytest` or your saved default checks are
   ticked, if they are in the allowed checks.
5. The last step only opens the card in Alerts. Approval stays there, with its digest.

**Your decisions (default first):**
- Freeze and hand off stay two buttons, so you see warnings in between. *Or one button that stops only when there
  is a warning.*

**Try it:**
- [ ] Make a plan on the phone from start to approval using only the main button.
- [ ] Every greyed-out button says why.
- [ ] Without a PC online, the plan says that file names could not be read yet, and you can still go on.
