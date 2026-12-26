# Next features, ready to start

Plans for the four "Next Objectives" in `CLAUDE.md`, checked against the code on 2026-12-26, after step 1 (schema v23).
**Step 1 is built and waits for your test. The others are plans.** Each step gets its own branch, so you can try it, debug it and accept it
before the next one starts.

| Step | Feature | Size | Start it by saying |
|---|---|---|---|
| 0 | Try the combined version | testing only | "Step 0: here is what I found" |
| 1 | Reviews that block over a guess | built | "Step 1: here is what I found" |
| 2 | Remove a PC, finished properly | small | "Start step 2" |
| 3 | Less clutter | medium | "Start step 3" |
| 4a | Plan tab: versions, copy, restore | medium | "Start step 4a" |
| 4b | Plan tab: guided steps | medium | "Start step 4b" |

"Start step N" accepts the defaults under **Your decisions**. To change one, say so in the same message, for
example "Start step 3, but show 20 finished runs".

## All open decisions

| Decision | Default | Other choice |
|---|---|---|
| 2a. A PC with an unfinished run | cannot be removed until the run is finished or removed | offer to remove both at once |
| 3a. Limits for the lists | the same on all devices | per device |
| 3b. "Needs you" and "Closed" about the same thing | one line | two lines, as today |
| 4a-1. Unsaved plan edits | survive a reload, gone when the tab closes | stay on that device until saved |
| 4b-1. Checking and handing off a plan | two buttons | one button that stops only at a warning |

The order puts reviews first because a wrong BLOCK stops every later test run. Steps 2 and 3 do not depend
on each other. 4b builds on 4a.

## How each step goes
1. Branch from the last accepted step.
2. Build it, run all tests, and try it with a stand-in model as was done for `test/all-new-features`.
3. You try the "Try it" list on your PC, in the separate copy (`docs/run-on-localhost.md`).
4. We fix what you find. Then you decide whether it goes into `main`.

Back up `state.db` before any version reaches the live coordinator: a newer database does not go back. Step 1 goes to
v23 and step 4a to v24; steps 2, 3 and 4b change no table.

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

**Built, not yet tried by you.** Branch `step-1-accept-review`. How it works: "Accept anyway" in
`docs/loop-schema-and-checkpoints.md`. The database goes to v23, so back up `state.db` first. Update the workers
too: they hold the text that tells reviewers when to block.

Two things differ from the plan: a reason may have at most 300 characters, like all other reasons, and a review that
gave no clear verdict cannot be accepted, because no reviewer judged the work.

**Try it:**
- [ ] "Fix add in calc.py", where `add` subtracts: the contrarian does not block it over a guess. Try it a few
      times; a model can still ignore the instruction.
- [ ] A review that blocks: Alerts shows the reviewer's words, and Accept anyway asks for a reason and the passkey.
- [ ] The same on the phone, with the passkey.
- [ ] After accepting, the run goes on, and the reason is in the story and in the draft pull request.
- [ ] A run whose tests failed has no Accept anyway button.

---

## Step 2. Remove a PC, finished properly

**Already there:** **Remove** under a PC that is offline or shut out. It withdraws access (shared token too), hides the
PC, keeps its history and needs a passkey. A removed PC has compute off, so work is never offered to it.

**Missing (tested):** a PC can be removed while an unfinished repo run is tied to it, and that run then waits for good.
There is no list of removed PCs and no way back except pairing again. The tools list still names removed PCs.

**You get:** a refusal that names the runs in the way, a **Removed PCs** list with **Restore**, and removed PCs gone from
every other screen.

**Build:**

| Part | Change |
|---|---|
| `coordinator/enroll.py` | `remove` first lets old leases expire, then refuses if the PC holds a lease or a run that is not completed and not removed has it as `repo_node_id`. The message names up to 3 runs and counts the rest. A BLOCKED run counts as unfinished. New `restore` and `removed`. |
| `coordinator/routes/enroll.py` | `GET /nodes/removed` and `POST /nodes/{id}/restore`. Restore turns the removed mark back into "shut out"; the PC works again only after a new pairing. Roles are kept as a suggestion, compute stays off. |
| `coordinator/tools.py` | `offered` skips removed PCs, through one shared helper that later queries use too. |
| `coordinator/preflight.py` | A run tied to a PC that was removed earlier says so, instead of "offline". |
| Action items | Removing closes the "went offline" items of tasks that this PC dropped (`tasks.dropped_by`). |
| `dashboard/pairing.js` | The refusal in plain words, the Removed PCs list (loaded only when opened), and a better text when a removed PC asks to join again: it says "takes its place" today. |

**Watch out for:**
- Finished work that is not on GitHub yet lies in the repo folder of the PC that did it. The question before removing
  names that work. It does not refuse: you may not want to publish it.
- No database change. `restore` and `remove` stay out of `_FREE`, so both need the passkey.
- Nothing is deleted: runs, leases and events keep the PC's name.

**Tests:** refused for a lease, a running run and a blocked run; allowed once that run is finished or removed; restore gives
"shut out" and an old token still gets 403; pairing after restore works; a removed PC appears in no other reply;
`GET /nodes/removed` works with the dashboard token only.

**Your decisions (default first):**
- **2a.** A tied run blocks removal; you remove or finish that run first. *Or offer to remove both at once.*

**Try it:**
- [ ] Remove an old PC: gone from Stage, Nodes and the tools list, but old runs still name it.
- [ ] Start its worker again: it is refused.
- [ ] Try a PC with an unfinished repo run: refused, and the run is named.
- [ ] Restore it, pair it again, and turn compute on.

---

## Step 3. Less clutter

**Already there:** blocked runs have their own list, publish requests can be tidied, older attempts are folded, removed
runs are loaded only when opened.

**Missing (tested):** the run list is simply the newest 15, so with 16 newer runs an active one is not listed. Alerts
loads the newest 50 notifications, so with 60 unread ones 10 cannot be seen. No list says that there is more.

**You get:** short lists that say how many more there are, and that never hide something that needs you.

**Build, in this order:**

| Part | Change |
|---|---|
| 1. `coordinator/app_config.py` | One group `display`, checked against sensible limits: read notifications 7 days and 20; finished runs 14 days and 10; publish requests 5; offline PCs 7 days; Stage 24 hours; stale after 3 days. No database change. |
| 2. `coordinator/run_lists.py` (new) | `GET /runs/overview`: all runs that are not finished, the finished ones within the limits, how many finished ones are left out, and which runs are stale. It replaces two of the dashboard's requests per refresh. `GET /runs` stays as it is. |
| 3. Notifications | `GET /notifications?view=short`: all unread ones, the read ones within the limits, and the number left out. |
| 4. Publish requests | Kept in view: waiting, running, and failed with no later success for the same work. Then the newest 5. The answer says how many are left out. |
| 5. `dashboard/show-more.js` (new) | One small helper for "Show N more", used by runs, removed runs (pages of 20), notifications, requests and PCs. What you opened stays open while the page refreshes. |
| 6. PCs | Offline for 7 days: folded under "N PCs not seen lately". The map shows PCs seen in the last 24 hours, holding work, or tied to an unfinished run. |
| 7. `dashboard/display-settings.js` (new) | The limits under **Deploy**, with "Back to the defaults". |

**Watch out for:**
- The Stage picks the first unfinished run to show. Once old unfinished runs are always listed, a forgotten one could take
  over the screen. Stale runs are therefore never picked by themselves.
- Stale means: `open`, no activity for 3 days, and no plan waiting for your approval. It is a label with a Remove button;
  the run is not hidden, because a PC may still pick it up.
- A PC that was paired but never connected has no "last seen". It counts from its pairing, or a new PC would be folded at once.
- `/config` needs a passkey for everything but the model order. `display` is added to that exception, with a test that no
  other setting gets through with it.
- `index.html` is at its limit of 250 lines. New parts are drawn by the scripts.
- An older coordinator has no `/runs/overview`; the dashboard then falls back to today's two requests.

**Tests:** 30 newer finished runs never push out an active, blocked or waiting one; 60 unread notifications are all listed;
every "N more" matches the real number; a failed request leaves only after the same work was published; limits delete no
row; the stale rule, with a pending plan; browser check at phone size.

**Your decisions (default first):**
- **3a.** The limits are the same on all devices. *Or set per device.*
- **3b.** "Needs you" and "Closed" about the same thing become one line. *Or two lines, as today.*

**Try it:**
- [ ] With more than 10 finished runs: 10 are listed, and "Show N more" gives the right number.
- [ ] An old run that is still running or blocked stays in the list.
- [ ] All unread notifications are visible, however many there are.
- [ ] Change a limit under Deploy, and see it on the phone.

---

## Step 4a. Plan tab: versions, copy, restore

**Already there:** adding and removing parts, going back one version, a warning when a newer version exists.

**Missing (tested):** archiving is final. Archived plans count toward the 50 that the list loads, so with 51 archived plans an
active one is not listed. No rename, copy, duplicate, move or undo. Unsaved edits are lost when the page reloads.

**Build, in this order:**

| Part | Change |
|---|---|
| 1. List | `GET /schematics?archived=true` or `false`; without it, all plans as today. The tab asks for active ones, and for archived ones only when that list is opened. |
| 2. Archive and restore | `POST /schematics/{id}/restore`. A new column `archived_from` (schema v24) remembers whether the plan was open, frozen or handed off. |
| 3. Rename | `PATCH /schematics/{id}`, only while the plan is open. |
| 4. Copy | `POST /schematics/{id}/copy`: newest version, repos and their start branches, as "Copy of ...". Not the chat, and not the permission for cloud models. |
| 5. Versions | `GET /schematics/{id}/drafts` lists number, author, date, summary and number of parts. **Look at** shows one without changing anything; **Bring back** saves it as a new version. |
| 6. Parts | Duplicate, move up or down, remove with **Undo**. |
| 7. Unsaved edits | Kept in the browser per plan, removed on save or discard. |
| 8. Files | `plan-draft.js` (222 lines) is split: `plan-parts.js` for parts, `plan-versions.js` for versions, `plan-keep.js` for unsaved edits. |

**Watch out for:**
- The title is part of what the agents are told, so a frozen plan cannot be renamed: you would approve something other than
  what you checked. Reopen it first.
- A duplicated part names the same files, and two parts side by side may not change the same file (tested: freezing is
  refused). In a repo plan the copy therefore starts after its original.
- Archived plans from before this step have no `archived_from`. A reopened plan keeps the number of its rejected run (tested),
  so the old state is worked out from the frozen version and from what became of the run, not from that number alone.
- Undo puts back the part and the "starts after" entries that pointed to it, and leaves later edits alone.
- A copy of a private repo's plan stays private: copying adds the repos again, without the permission.
- Kept edits are offered only if the plan is still open and they still have the right form. Today's warning about a
  newer version stays.
- `restore`, `copy` and the rename need no passkey, like the other plan actions. None of them can start work or approve a plan.

**Tests:** archive and restore from all three states, with old rows too; restoring never touches a run; a copy has no chat and no
cloud permission; drafts stay append-only; undo with dependencies; reload with unsaved edits in a real browser; an upgrade
from v23 that keeps every row.

**Your decisions (default first):**
- **4a-1.** Unsaved edits survive a reload but are gone when the tab closes, because a plan can be about a private repo.
  *Or keep them on that device until saved.*

**Try it:**
- [ ] Edit, reload: the edits are still there. Remove a part, then undo.
- [ ] Archive a plan and restore it. Copy one that uses a private repo: it says that its chat stays on your PC.
- [ ] Bring back version 1 of a plan that has 3 versions: it becomes version 4.

---

## Step 4b. Plan tab: guided steps

**Already there:** the coordinator asks for the file names by itself when a repo is added and when a plan is frozen, so nothing
is needed there but a clearer message. After hand-off there is a button to Alerts.

**You get:** the steps **Describe, Parts, Check, Approve** at the top, one main button for the next one, and a reason next to
every button that cannot be pressed.

**Build, in this order:**

| Part | Change |
|---|---|
| 1. `dashboard/plan-steps.js` (new) | One pure function: from the plan's state to the current step, the main button and the reason for each disabled button. No new state on the server. |
| 2. Main button | See the list below. Other buttons stay, but look secondary. |
| 3. New plan | Starts with one empty part. It is not a saved version, and leaving it asks nothing. |
| 4. Checks | A new part in a repo has your saved default checks ticked, else `pytest`, if it is allowed. |
| 5. File names | "No PC has read the file names yet. You can go on; a wrong path will not be noticed until then." A failed reading gets a **Try again** button. |

| State | Main button |
|---|---|
| Nothing written yet | Write the plan |
| A model is answering | none, "Writing..." |
| Unsaved changes | Save changes |
| Saved, being edited | Check the plan (today: Freeze the plan) |
| Frozen | Hand off for approval |
| Waiting in Alerts | Review it in Alerts |
| Rejected | Edit again |
| Approved | Show the run |

**Watch out for:**
- Without a planning model, "Write the plan" cannot work. The main button is then **Save changes** for the part you write
  yourself, with a link to the planning models.
- `pytest` fails in a repo without Python tests, so a run there could never pass. The tick is only a suggestion, and the
  text next to it says so.
- If a plan has several repos, a part must say which one it is for. That becomes a reason too, instead of an error later.
- Approving stays in Alerts, with its digest. Nothing in the Plan tab may do it.

**Tests:** the function for every state in the table, and that no button is ever disabled without a reason; a test that no
script of the Plan tab calls `approve`; one plan from start to approval in a real browser at phone size, using only the main button.

**Your decisions (default first):**
- **4b-1.** Checking and handing off stay two buttons, so you see warnings in between. *Or one button that stops only
  when there is a warning.*

**Try it:**
- [ ] Make a plan on the phone from start to approval using only the main button.
- [ ] Every greyed-out button says why.
- [ ] With no PC online, the plan says that file names could not be read yet, and you can still go on.
