# Next features

Plans for the four "Next Objectives" in `CLAUDE.md`, checked against the code on 2026-12-26, after step 1 (schema v23).
**All steps are built and wait for your test.** Each step gets its own branch, so you can try it, debug it and accept it
before the next one starts.

| Step | Feature | Size | When you have tried it, say |
|---|---|---|---|
| 0 | Try the combined version | testing only | "Step 0: here is what I found" |
| 1 | Reviews that block over a guess | built | "Step 1: here is what I found" |
| 2 | Remove a PC, finished properly | built | "Step 2: here is what I found" |
| 3 | Less clutter | built | "Step 3: here is what I found" |
| 4a | Plan tab: versions, copy, restore | built | "Step 4a: here is what I found" |
| 4b | Plan tab: guided steps | built | "Step 4b: here is what I found" |

Every step was built with its default. To change one, say so when you report on that step:

| Decision | Built as | Other choice |
|---|---|---|
| A PC with an unfinished run | cannot be removed until the run is finished or removed | offer to remove both at once |
| Limits for the lists | the same on all devices | per device |
| "Needs you" and "Closed" about the same thing | one line | two lines |
| Unsaved plan edits | survive a reload, gone when the tab closes | stay on that device until saved |
| Checking and handing off a plan | two buttons | one button that stops only at a warning |

Each branch holds the steps before it, so `step-4b-plan-steps` has everything. A problem in an early step is fixed on that
step's branch and then carried into the later ones.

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

**Built, not yet tried by you.** Branch `step-2-remove-pc`, on top of step 1. How it works: "Taking a PC out of service" in
`docs/worker-app.md`. No database change.

**Try it:**
- [ ] Remove an old PC: gone from Stage, Nodes and the tools list, but old runs still name it.
- [ ] Start its worker again: it is refused.
- [ ] Try a PC with an unfinished repo run: refused, and the run is named.
- [ ] Restore it, pair it again, and turn compute on.

---

## Step 3. Less clutter

**Built, not yet tried by you.** Branch `step-3-less-clutter`, on top of step 2. How it works: `docs/short-lists.md`. No
database change.

**Try it:**
- [ ] With more than 10 finished runs: 10 are listed, and "Show N more" gives the right number.
- [ ] An old run that is still running or blocked stays in the list.
- [ ] All unread notifications are visible, however many there are.
- [ ] Change a limit under Deploy, and see it on the phone.

---

## Step 4a. Plan tab: versions, copy, restore

**Built, not yet tried by you.** Branch `step-4a-plan-versions`, on top of step 3. How it works: "The Plan tab" in
`docs/schematics-and-model-lists.md`. The database goes to v24, which adds one column.

**Try it:**
- [ ] Edit, reload: the edits are still there. Remove a part, then undo.
- [ ] Archive a plan and restore it. Copy one that uses a private repo: it says that its chat stays on your PC.
- [ ] Bring back version 1 of a plan that has 3 versions: it becomes version 4.

---

## Step 4b. Plan tab: guided steps

**Built, not yet tried by you.** Branch `step-4b-plan-steps`, on top of step 4a, so it holds everything. How it works: "The
Plan tab" in `docs/schematics-and-model-lists.md`. No database change.

**Try it:**
- [ ] Make a plan on the phone from start to approval using only the main button.
- [ ] Every greyed-out button says why.
- [ ] With no PC online, the plan says that file names could not be read yet, and you can still go on.
