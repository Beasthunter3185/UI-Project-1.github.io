# Next features

Plans for the four "Next Objectives" in `CLAUDE.md`, checked against the code on 2026-12-26, after step 1 (schema v23).
**Steps 1 to 4b are built; 5 to 9 are plans.** Each step gets its own branch, so you can try it, debug it and accept it
before the next one starts.

| Step | Feature | Size | When you have tried it, say |
|---|---|---|---|
| 0 | Try the combined version | testing only | "Step 0: here is what I found" |
| 1 | Reviews that block over a guess | built | "Step 1: here is what I found" |
| 2 | Remove a PC, finished properly | built | "Step 2: here is what I found" |
| 3 | Less clutter | built | "Step 3: here is what I found" |
| 4a | Plan tab: versions, copy, restore | built | "Step 4a: here is what I found" |
| 4b | Plan tab: guided steps | built | "Step 4b: here is what I found" |
| 5 | Test a cloud model before it is used | plan, small | "Start step 5" |
| 6 | Take turns between free models, within their limits | plan, medium | "Start step 6" |
| 7 | Put the parts of a repo plan together | plan, large | "Start step 7" |
| 8 | One place to start work: Build | plan, medium | "Start step 8" |
| 9 | Assistant chat with fixed commands | plan, large | "Start step 9" |

Tried by the operator on 2026-12-26 and 27 and working: steps 1, 3, 4a, 4b. Step 2 is still to try.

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

---

# Plans for steps 5 to 9

Written on 2026-12-27, not built. Runtime stays free: free cloud tiers and your own PCs only.

## Step 5. Test a cloud model before it is used
**Why:** **Test connection** only proves that the key works. A model can still ignore the verdict line, miss an obvious
bug, or refuse a prompt of normal size, and today you find out in the middle of a run.

**Already there:** the live model list (`model_catalog.py`), the key test, the verdict parser (`prompting.judge`).

**Plan:**
- A **Try this model** button that sends a few fixed prompts through the same code as a real review: good code that must
  pass, code with a planted bug that must fail, and a longer review of a set size.
- Stored per provider and model: passed or not, why, seconds, the largest input that worked, and the date. Never the answers.
- Next to each model in the lists: "Passed 27 Dec, 4 s, up to about 6,000 tokens" or "Not tested".
- It runs only when you press it, because it uses up part of the day's free requests. The prompts are ours, never your code.

**Decision:** an untested model in a list gives a warning (default), or is refused.

**Try it:** test a good model, a retired one, and one that is too small for the long review.

## Step 6. Take turns between free models, within their limits
**Why:** a list always starts at the top, so the first provider carries everything until it refuses. Only the requests
per minute are counted, in memory; the day's allowance is not.

**Already there:** lists that move on after a refusal at no retry cost (`hierarchy.py`), pauses after a 429 (`limits.py`),
and rework that sends only the last answer and the reviewer's problem list (`handoff_notes.py`).

**Plan:**
- A switch per list: **From the top** (as now) or **Take turns**. Taking turns picks the usable model with the largest
  share of its day left.
- Requests and tokens per provider and day are stored, so a restart does not forget them. You set the daily limits,
  because providers change them. A provider that is used up is skipped before it refuses.
- **Turns are taken per part, not per attempt.** A part keeps its reviewer while it can answer. A new reviewer in every
  round would raise new objections every time, and the retries would run out.
- Size check before sending, using the input size found in step 5. If a review does not fit, the next model with room takes
  it. Nothing is cut silently. If none has room, the PC reviews it.
- The planner is asked for small parts: one purpose, few files, reviewable in one go.

**Decision:** only the reviewers take turns (default), or the developer of text runs too.

**Try it:** set a daily limit of 2 and start two runs: the third review goes to the next provider, and no retry is lost.

## Step 7. Put the parts of a repo plan together
**Why:** each part ends on its own branch and nothing merges them. This is what keeps large projects from working.

**Plan:**
- After all parts passed, one last task on the run's PC merges their branches in order into one `wip/` branch, in a
  worktree of its own. Git does the merge, not a model.
- Then the run's checks run on the whole, and one reviewer reads the combined change.
- A conflict or a failing check goes back to one developer task that may touch only the files involved. If that fails too,
  the run stops and names the parts.
- Publishing then offers this one branch. The step is shown on the approval card and is part of its digest.

**Decision:** on for every repo plan with two or more parts (default), or a tick box per plan.

**Try it:** a plan with two parts in different files, then one where both parts pass alone but fail together.

## Step 8. One place to start work: Build
**Why:** **Deploy** and **Plan** both start work, choose models and add repos, and Deploy also holds all settings.

**Plan:**
- **Build** replaces Plan: one box, "What do you want built?". **Start now** makes a simple run, as Deploy does today.
  **Plan it first** opens the guided steps. Choices of model and retries are folded away with sensible defaults.
- **Settings** replaces Deploy: models and limits, provider keys, GitHub, tools, lists, sign-in.
- One model list per role, used everywhere, with the test results of step 5 beside each model.
- Only the dashboard changes. The API, the passkey rules and the approval in Alerts stay as they are.

**Decision:** the presets stay as four buttons, or become one choice: Private, Mixed, Fast (default).

**Try it:** start a small task and a plan on the phone without opening Settings.

## Step 9. Assistant chat with fixed commands
**Why:** say what you want in your own words, and let the system find the right action.

**How it works:** a capable model (free cloud, or your PC) answers in text and may add one command from a fixed list, as
fields: `{"command": "why_stopped", "run": "2c99156a"}`. **Ordinary code, not a second model, checks and runs it**: the
name must be on the list and every field must be valid. The result goes back to the model, which explains it. Agents that
look things up in a repo already work this way (`worker_node/lookups.py`).

A small model is worth adding only if the commands often come out malformed: it could rewrite them, and the same check
would still decide. It must never be what allows a command.

**The way of working it copies** is the one used to build this project with Claude Code:

| Step | Here today | Missing |
|---|---|---|
| Look first, then plan | the planner sees file names only | reading files on the PC before it plans, read-only, as developers do |
| A written plan with a default for each choice | parts and open questions in Plan | a suggested answer for each question, so "go" is enough |
| Nothing starts before you say so | approval in Alerts | nothing |
| One step at a time, each on its own branch | parts, checks and reviews | one combined result (step 7) |
| Prove it, and say what was not proven | checks and reviews | a short closing report: what changed, what was tested, what was not, what you should try |
| You try it, it gets fixed | copy the plan, or start again | "This part is wrong: ..." starts a fix on the finished work, with its history |
| Project rules that hold every time | notes between parts | a rules file in the repo that planner, developer and reviewers all get |

Code fixes the order of these steps and stops at each approval. The model fills in one small step at a time, because a
small model loses its way in a long session where Claude Code would not.

**Plan, in four parts:**
- **9a, looking only:** runs, why one stopped, which PCs are ready, what needs you, limits left.
- **9b, preparing:** makes a plan draft, copies a plan, fills in a run. You press the button that starts it.
- **9c, acting:** a few actions after your press and, where needed today, your passkey: start, stop, unblock, remove.
  Approving, accepting a review, publishing, keys and permissions are never commands.
- **9d, the whole way of working:** planning that reads the code, the rules file, the closing report, and fixes on
  finished work.

**Limits that stay:** no shell commands. Text from repos, reviews and web pages is data and can never add a command that
runs without your press. Private repos stay with local models. A cloud model sees only what the command returned.

**Decision:** the chat is a tab of its own (default), or a box that opens over every tab.

**Try it:** "Why did my last run stop?", "Is my laptop ready?", and "Plan a script that renames my photos".

## After that
Two loops at once on one PC, `llama.cpp` for larger models, and limiting how long a review model thinks. They wait for
speed numbers from both PCs.
