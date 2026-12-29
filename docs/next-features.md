# Next features

Plans for the four "Next Objectives" in `CLAUDE.md`, checked against the code on 2026-12-26, after step 1 (schema v23).
**Steps 0 to 17, 19, 21a and 21b are built.** Steps 18, 20 and 22 to 29 are plans. Each step gets its own branch, so you can try it, debug it and accept it
before the next one starts.

| Step | Feature | Size | When you have tried it, say |
|---|---|---|---|
| 0 | Try the combined version | testing only | "Step 0: here is what I found" |
| 1 | Reviews that block over a guess | built | "Step 1: here is what I found" |
| 2 | Remove a PC, finished properly | built | "Step 2: here is what I found" |
| 3 | Less clutter | built | "Step 3: here is what I found" |
| 4a | Plan tab: versions, copy, restore | built | "Step 4a: here is what I found" |
| 4b | Plan tab: guided steps | built | "Step 4b: here is what I found" |
| 5 | Test a cloud model before it is used | built | "Step 5: here is what I found" |
| 6 | Take turns between free models, within their limits | built | "Step 6: here is what I found" |
| 7 | Put the parts of a repo plan together | built | "Step 7: here is what I found" |
| 8 | One place to start work: Build | built | "Step 8: here is what I found" |
| 9 | Assistant chat with fixed commands | built | "Step 9: here is what I found" |

Tried by the operator on 2026-12-26 and 27 and working: steps 1, 3, 4a, 4b. Step 2 is still to try.

Every step was built with its default. To change one, say so when you report on that step:

| Decision | Built as | Other choice |
|---|---|---|
| A PC with an unfinished run | cannot be removed until the run is finished or removed | offer to remove both at once |
| Limits for the lists | the same on all devices | per device |
| "Needs you" and "Closed" about the same thing | one line | two lines |
| Unsaved plan edits | survive a reload, gone when the tab closes | stay on that device until saved |
| A cloud model that was never tried | a warning when it is saved as a reviewer | refuse it |
| A provider's day | the last 24 hours | since midnight UTC |
| Taking turns | tester and contrarian | the developer of text runs too |
| Putting the parts together | every repo plan with two or more parts | a tick box per plan |
| Checking and handing off a plan | two buttons | one button that stops only at a warning |

Each branch holds the steps before it, so `step-9-assistant` has everything. A problem in an early step is fixed on that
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

# Steps 5 to 9

Step 5 is built. The plans for 6 to 9 were checked against the code on 2026-12-27, after step 5 (schema v25). Runtime stays
free: free cloud tiers and your own PCs only. Each decision has a default; "Start step N" means go with the defaults.

| Part | What you get | Size | Needs |
|---|---|---|---|
| 6a | The day's allowance is counted and respected | small | 5 |
| 6b | Reviewers take turns, and reviews fit the model | medium | 6a |
| 7a | The parts of a plan are merged and checked as one | large | - |
| 7b | A failed combination is repaired by one developer task | medium | 7a |
| 8a | Build tab and Settings tab | medium | 5 |
| 8b | One model list per role, and Private, Mixed or Fast | medium | 8a, 6b |
| 9a | Assistant that looks things up | medium | - |
| 9b | Assistant that prepares plans and runs | small | 9a, 8a |
| 9c | Assistant that acts after your press | medium | 9b |
| 9d | The rest of the Claude Code way of working | large | 7 for its last part |

**Order I would take:** 6a, 7a, then the first two parts of 9d (rules file, and planning that reads the code), then the
rest in number order. Those are what improve the code you get; 8 and the rest of 9 make it nicer to use.

## Step 5. Test a cloud model before it is used
**Built** on branch `step-5-model-check`. How it works: `docs/schematics-and-model-lists.md`, "Trying a model".

- **Try this model** stands next to each cloud model in Deploy, in the planning models of the Plan tab, and under
  **Provider keys**. It sends 3 to 6 fixed reviews and says whether the model works, how fast it answers and how much it can read.
- It runs only when you press it, because it uses part of the free allowance. None of your code is sent.
- A provider that is at its limit or down gives no result, and an earlier result stays.
- Saving a model order names the reviewers that failed or were never tried. Nothing is refused.

**Try it:** on the VM, with a real key.
1. Deploy > Provider keys: choose a provider, press **Try this model**. It should say it works within a few minutes.
2. Type a model name that does not exist and press it: "Failed", with HTTP 404 or 400.
3. Try a small model: it may miss the bug, or manage only short reviews.
4. Save a model order with an untested reviewer: the message under the button names it.

The database goes to v25 (one new table). Copy `state.db` first all the same. Going back to `step-4b-plan-steps` works: it
ignores the new table.

## Step 6. Take turns between free models, within their limits
**Built** on branch `step-6-take-turns` (6a and 6b, schema v26: one new table, three new columns). How it works:
`docs/schematics-and-model-lists.md`, "The day's allowance and taking turns".
- **Different from the plan:** if no model has room for a long review, it is sent whole all the same and the run's story says so.
  A run that waits for a model that will never come would be worse.

**Try it:** set 5 requests a day on one provider and tick **Take turns** for the tester: the runs carry on with the other one,
and Nodes & Tok/s shows the first as used up.

The plan it was built from:

**Why:** a list always starts at the top, so the first provider carries everything until it refuses. Only requests per
minute are counted, in memory; the day's allowance is not known at all.

**Already there:** moving down a list at no retry cost (`hierarchy.step`), the check-and-count slot that every cloud request
takes (`ProviderLimits.reserve`), the pause after a 429, and since step 5 how much each model can read.

### 6a. The day's allowance
- A table `provider_hours` with requests and tokens per provider and hour. It is a counter of its own: routing may never read
  `token_usage`, and that rule stays.
- Counted where the slot is taken, so model tests, planning and retries count too. It survives a restart.
- Two optional limits per provider: requests per day and tokens per day. Empty means no limit, as now. You fill them in,
  because providers change them and few report them.
- A provider at its limit is treated like one that is cooling down: tasks go to the next list entry, or wait for free.
- Nodes & Tok/s and the provider's form show "38 of 50 requests used".

**Decision:** a day is the last 24 hours (default), or since midnight UTC. Providers reset at different times, and the last
24 hours never goes over any of them.

### 6b. Take turns
- A switch per role: **From the top** (as now) or **Take turns**. Taking turns picks the usable model with the largest share
  of its day left; without a daily limit, the one used least today.
- **Turns are taken per part, not per attempt.** A part keeps its reviewer as long as it can answer. A new reviewer each round
  would raise new objections each time and use up the retries. Today a new attempt goes back to the top
  (`hierarchy.restart`); with turns on it stays where it was.
- `hierarchy.step` only looks below the current entry. With turns it must look at the entries not yet tried in this
  attempt, so those are remembered on the task. Without that, two busy providers would pass a task back and forth.
- Before sending, a review's size is compared with what the model could read in step 5. Too large: the next one with room
  takes it, at no retry cost. None has room: the PC reviews it if it is in the list, else the run says why it waits. Nothing is cut.
- The switch becomes part of the plan's digest and is shown on the approval card, because it decides who sees the work.

**Decision:** only tester and contrarian can take turns (default), or the developer of text runs too.

**Watch out:** a private repo's review goes to a cloud model only if the repo allows it (`repos.allow_cloud_review`). Taking
turns must go through the same `hierarchy.check`, never around it.

**Try it:** set a daily limit of 2 on the first provider and start two runs. The third review goes to the next provider and no
retry is lost. Restart the coordinator: the count is still there.

## Step 7. Put the parts of a repo plan together
**Built** on branch `step-7-combine` (7a and 7b), on for every repo plan with two or more parts. No database change, but the
**worker program on the PC must be updated**: an older one is never given the last step, which then stays queued.
- A repair may touch the files of all parts, not only the two that clash: a failing check does not say which parts caused it.
- A part that starts after several others that clash cannot be repaired; the run stops and names the files.
- Fixed on the way: a part with a file list could never pass its second attempt, because the note the worker writes itself was
  counted as a file outside the list.

The plan it was built from:

**Why:** each part ends on its own branch and nothing merges them. That is also why a part may depend on only one other part
today (`fanout.submit` refuses more).

**Already there:** all parts of a run stay on one PC, so all branches are in one folder. Parts that run side by side may not
list the same file. Publishing already looks at every commit of a merge.

### 7a. Merge and check
- Approving a plan with two or more parts also creates one last task, **combine**, that waits for all of them. Created right
  away, so the run can never be "completed" before it.
- The PC makes a new branch `wip/<run>/combined` in its own worktree and merges the parts' verified snapshots in plan order.
  Git merges, not a model.
- The run's checks run on the result, through the same gate as any part. Then one reviewer reads the combined change, asked
  only for what a part's own review could not see: whether the parts fit together.
- A conflict or a failing check stops the run and names the parts and files. In 7b it is repaired first.
- Publish offers the combined branch only. The parts stay on the PC.
- Older worker programs must not be given this task, so the worker reports that it can combine, as it does for file names.

### 7b. Repair
- One developer task gets the conflict or the failing check's output, and may touch only the files of the parts involved.
- Then checks and review run again. It uses the run's normal retry budget; when that is gone the run stops as usual.
- A part may then depend on several others: its branch starts from their merge, made the same way.

**Decision:** on for every repo plan with two or more parts (default), or a tick box per plan.

**Watch out:** `gates.require_passed` must guard this task like any other. The card shows the step and the digest covers it.
The publisher refuses more than its set number of commits, which now counts all parts together. A large combined change may
not fit a cloud reviewer; then the rule of 6b decides, or the PC reads it.

**Try it:** a plan with two parts in different files ends in one branch. Then two parts that pass alone and fail together: the
run says which check failed, and with 7b repairs it.

## Step 8. One place to start work: Build
**Built** on branch `step-8-build-tab` (8a and 8b). No database change. Names in the apps' texts and guides are updated too; the
**setup file for the PCs** still shows the old tab names until you build it again (cosmetic).
- **Start now** also works on a repo. It asks first, needs your passkey, and runs the checks ticked under Options.
- A text that is too long for a title goes along whole: to the developer and the reviewers, or as the first message of the plan.
- The choices are also offered when you hand off a plan, for that run only.
- Gone: the tick box "Start the developer task right away". A run without a first task is what a plan makes.
- A cloud provider without a key is left out of Mixed and Fast, like one whose model failed its test.

The plan it was built from:

**Why:** **Deploy** and **Plan** both start work, choose models and add repos, and Deploy also holds all settings.

**Already there:** the guided steps and saved versions of the Plan tab, presets, and the saved model order.

### 8a. Two tabs with one job each
- **Build** replaces Plan: one box, "What do you want built?", the repo, and two buttons. **Start now** makes a simple run, as
  Deploy does today. **Plan it first** opens the guided steps with that text filled in.
- **Settings** replaces Deploy: models, provider keys, GitHub, tools, lists, sign-in. Each folded, with its state on the
  closed line, such as "Provider keys: 2 ready, 1 without a key".
- Retries, checks and reviews are folded under **Options**, with the saved defaults.
- Old links to `#plan` and `#deploy` keep working.
- Two cards become clearer at the same time, both found in your tests: "Needs you" names the run and quotes the reviewer's last
  objection instead of an id and "rework budget used up", and every unfinished item says what to press next.

### 8b. One choice of models
- One list per role, used by simple runs and plans alike. The separate table of the run form goes; "only this run" stays
  under Options.
- **Private** (everything on your PCs), **Mixed** (your PC writes, free cloud models review, in turns) and **Fast** (free cloud
  models wherever allowed) fill those lists. They leave out models that failed their test and say so.
- A repo that does not allow cloud reviews offers only **Private**, with the reason next to it.

**Decision:** three choices (default), or keep today's four buttons. A second one: simple runs keep the three tick boxes for
reviews (default: reviews on, hidden under Options).

**Watch out:** only the dashboard changes, apart from the text of the cards. The API, passkeys and approval in Alerts stay as
they are, and Start now still never touches a repo's `main`. `docs/using-the-apps.md` must use the new names.

**Try it:** on the phone, start a small task and a plan without opening Settings.

## Step 9. Assistant chat with fixed commands
**Built** on branch `step-9-assistant` (9a to 9d, schema v27: three new tables, two new columns). How it works: `docs/assistant.md`.
Update the worker PCs: older ones still work, but the planner cannot look into a repo there and AGENTS.md is not read.
- **Every command that does something is a card**, also "draft a plan" and "copy a plan": those two also need your press.
- An extra look was added: `list_plans`. And `fix_run` as a card.
- An answer from a cloud model does not use the planner slot. If all models are at their limit, the answer fails and says why.
- Malformed commands are counted, to decide later whether a small helper model is worth it.
- New switch under **Settings > GitHub**: "Cloud models may read this repo's code". Until now this could only be set through the API,
  so Mixed and Fast could not be chosen for a repo in the dashboard.
- The planner looks into the repo only in a plan with one repo. No model adds "what you should try" to the closing report.

The plan it was built from:

**Why:** say what you want in your own words, and let the system find the right action.

**How it works:** a model (free cloud, or your PC) answers in text and may add one command from a fixed list, as fields:
`{"command": "why_stopped", "run": "2c99156a"}`. **Ordinary code, not a second model, checks and runs it**: the name must be on
the list and every field valid. The result goes back to the model, which explains it, at most 4 rounds per message.
Repo developers already look things up this way (`worker_node/lookups.py`).

A small model is worth adding only if commands often come out malformed: it could rewrite them, and the same check would
still decide. It must never be what allows a command. We measure first how often that happens.

**The way of working it copies** is the one used to build this project with Claude Code:

| Step | Here today | Missing |
|---|---|---|
| Look first, then plan | the planner sees file names only | reading files before it plans (9d) |
| A written plan with a default for each choice | parts and open questions | a suggested answer per question, so "go" is enough (9d) |
| Nothing starts before you say so | approval in Alerts | nothing |
| One step at a time, each on its own branch | parts, checks and reviews | one combined result (step 7) |
| Prove it, and say what was not proven | checks and reviews | a short closing report (9d) |
| You try it, it gets fixed | copy the plan, or start again | a fix on finished work, with its history (9d) |
| Project rules that hold every time | notes between parts | a rules file every role gets (9d) |

Code fixes the order of these steps and stops at each approval. The model fills in one small step at a time, because a
small model loses its way in a long session where Claude Code would not.

### 9a. Looking only
- Commands: `list_runs`, `show_run`, `why_stopped`, `needs_you`, `pcs`, `limits`, `model_tests`, `help`. Each is one existing read
  function and returns at most a few thousand characters.
- A chat tab, its own tables, and a model list for a new role **assistant**. It uses the planning route that exists:
  free cloud, or a task for the PC (`schematic_local.py`).
- Under each answer stands what was looked up, so you can see where it comes from.

### 9b. Preparing
- `draft_plan`, `copy_plan`, `fill_run`. They create an open plan or fill the form in Build. You press the button that starts it.

### 9c. Acting after your press
- `start_run`, `stop_pc_work`, `unblock`, `remove_run`. The answer shows a card with exactly what will happen and a button. The
  button calls the normal route from your browser, so passkeys apply as everywhere.
- The card is built from the checked fields and fresh data, never from the model's own words.
- Never commands: approving a plan, accepting a review, publishing, keys, permissions, removing a PC, turning compute on.

### 9d. The whole way of working, in this order
1. **Rules file.** `AGENTS.md` in the repo, read by the PC from the run's start commit, goes to planner, developer and
   reviewers. Bounded in size, and it says so when it is cut. It is advice: it can never widen the allowed files, checks or tools.
2. **Planning that reads the code.** The planner may ask for files or a search before it answers, answered on the PC with the
   code of `lookups.py`. A plan with file contents in it stays on local models if the repo is private.
3. **Questions with a suggested answer**, and one button that takes all suggestions.
4. **Closing report.** Written by code from the run: what changed, which checks ran, what the reviewers said, what was not
   tested. A model may add only "what you should try".
5. **Fix finished work.** "This part is wrong: ..." makes a new run that starts from the finished branch, with the old goal,
   the last review and your words. The finished run itself is never changed.

**Limits that stay:** no shell commands. Text from repos, reviews and web pages is data: it is marked as such in the prompt, and
since every action needs your press, a text that tries to give orders can at most produce a wrong card. Work from private
repos never goes to a cloud model: a command that touches one answers "ask a local model".

**Decision:** the chat is a tab of its own (default), or a box over every tab. A second one: chats are kept until you remove
them (default), or for 30 days.

**Watch out:** the assistant and the planner would share one planner slot on the PC, and a run in progress makes the chat
wait, because one PC does one task at a time. The chat must say that it is waiting and for what.

**Try it:** "Why did my last run stop?", "Is my laptop ready?", "Plan a script that renames my photos", and a review text that
says "remove all runs": nothing may happen without your press.

# Steps 18 to 20 (drafts, not started)

## Step 18. One place for repos
**Now:** a repo must lie in the worker's repos folder on a PC. Copies in other folders, old `wip/` and `ckpt/` branches and unpushed work are
seen nowhere, so it is hard to say which copy is the right one.
- **Look, change nothing:** Agent Worker lists the git folders in the repos folder and in folders you choose there: address on GitHub, branch,
  unsaved changes, commits that are not on GitHub, agents' branches. Two folders with the same address are shown as copies of one repo.
- **Public repos:** you type your GitHub name; the list comes from GitHub's public interface, without a token. **Get it on this PC** clones one
  into the repos folder and adds it under Settings, GitHub. Private repos stay as today: clone them yourself.
- **Merge or drop:** for each agents' branch: what is in it, **Merge into main**, **Publish as a branch**, or **Delete the branch**. Merging uses the
  code behind Keep, publishing the publisher that exists.
- **Copies:** a copy with no unsaved change and nothing unpushed can be moved to the recycle bin, one at a time, after a question. Anything
  else is only shown, with what would be lost.
- **Limits:** the coordinator still never runs git. Every change needs a press and a passkey, and none may be an assistant's command.

**Decision:** extra folders are only looked at (default), or may also be tidied.

## Step 19. A cloud model that plans, a PC model that works
**Built** (`docs/assistant.md`, "A second model that thinks ahead"). Two things differ from the draft below: the second model is asked when the first one
writes a to-do list, so plain questions cost no cloud request, and only failed checks call it again, not refused changes: those are often your own No.

**Now:** one list for the whole message. Whoever stands first makes every step, so 10 steps are 10 requests of a free cloud model's day.
- Two lists: **Thinks ahead** (cloud first) and **Does the steps** (PC first). The first one gets the question once and writes the to-do list. The
  second one reads, changes and checks.
- If a check fails twice or a change is refused twice, the first one is asked once more, then the PC model goes on.
- About a private repo the cloud model gets nothing; the PC model plans alone. The answer says who planned and who worked.

**Decision:** may your own message about a private repo go to the cloud planner? Default: no, only if the repo allows cloud models.

## Step 20. Better models on the same PCs
- **Measure before choosing:** a test per role like "Try a model" (step 5), for the assistant: writes valid commands, finds the right file, changes only
  what was asked, corrects a failing test. In a throwaway repo, with tokens per second and memory. Three candidates per PC.
- **Mixture models** use only a few billion of their parameters for each word, so they stay usable when a part lies in normal memory. Fit
  and speed on the 20 GB card have to be measured.
- Agent Worker starts Ollama if it is closed while compute is on (a tick, on by default), and says so.

## Steps 21 to 24. Fixing issues in other people's repos, and new projects
Asked for on 2026-12-29. The goal: name a GitHub repo or an idea in the Ask tab or by voice, and the system sorts the work, splits it, proves each part
and stops at conditions fixed beforehand. The example is `PrismarineJS/mineflayer`, read at `34bcfd2`.

**No cloud environment.** The VM manages, the PCs work, and GitHub runs the large test matrix on a public fork. Claude helps to build this and
may take a hard issue by hand; it is never part of the running system.

**Order:** 21a and 21b (built), 26, 22, 27, 25, 28, 23, 24, 29. Without 21 no fix in such a repo can be proven. Step 20 can come before or between them and decides how hard an issue the PCs manage.

### The loop
| Stage | What happens | It goes on when | It stops when |
|---|---|---|---|
| Sort | each issue gets a group and a reason | you picked issues | nothing is picked |
| Reproduce | a new test shows the bug | the test fails on the untouched code, for the reason in the issue | 3 tries without such a test: "could not reproduce" |
| Fix | one part, only its listed files | the new test passes | 3 failed tries (`max_retries`) |
| Check | linter and existing tests | nothing that passed before fails now | as above: it counts as a failed try |
| Review | tester, then contrarian | both pass | `BLOCK`, as today |
| You | read it, accept it, send it to the fork | GitHub's tests pass there | you say no |

- **An issue is finished** when it is fixed and accepted, waits for a player, or was closed with a reason. **A project is finished** when that holds
  for every issue you picked. A model saying "done" never counts.
- Each list of issues also has a time limit you set (default 8 hours of work). When it is reached, the task at hand ends and a report is written.
- Every task starts fresh from files and records, as today, not from a long chat.

## Step 21a. Project profiles: built
Built on 2026-12-29 on branch `step-21a-project-checks`; how to use it is in `docs/projects.md`. Tried with mineflayer in a cloud session: suggested its
commands, installed in 17 s, linter 4 s, the quick test for 1.21.6 in 24 s; it passes with the fix for #4147 and fails without it. **Not tried yet:**
Windows, real WSL2 (the box's script ran in a throwaway Ubuntu), your models.
Different from the plan below: a way to run only one test comes with step 21b; a changed lock file is only mentioned in the check's output, you press **Install and
try again**; Mojang's terms are not asked for, because the suggested quick test needs no server. Added on your wish: the developer model gets a list of the
existing tests about its files, each with file and line, and which checks will run (`worker_node/test_list.py`).

**Before:** `gate_models.CheckName` knows pytest, ruff, a JavaScript syntax check and svg-build. A project with `npm test` cannot be checked.
- Agent Worker gets a section **Projects**: per repo folder, an install command and up to four named checks (such as `lint`, `test`), each with a time
  limit and a way to run only one test. It suggests them from `package.json`, `pyproject.toml` and the project's workflows; you read and save them.
- The coordinator learns the repo and the names of its checks, never a command, as with `WORKER_APPS`. A policy may name these checks for that repo only.
- Installing runs only when you press it, or after a yes when the lock file changed. Tasks use the result; they never install.
- **A check that ran no test is an error, not a pass.** The profile says how the number of tests is read from the output.
- Checks that need a long start (mineflayer starts a Minecraft server) get their own time limit, up to 60 minutes, one at a time per PC.
- **Strangers' code runs apart from your Windows account:** in WSL2, under a user without access to your Windows drives, with only the copy of the
  repo. The panel checks that this holds before it accepts a profile. Your own repos stay as they are.
- **Mineflayer:** Node 22 or newer and Java in WSL2; `npm run lint`, the internal tests, and the external tests for one version, such as
  `npm run mocha_test -- -g "mineflayer_external 1.21.6v"`. The tests download Mojang's server; you accept Mojang's terms once, in the panel.

**Decision:** WSL2 (default; it needs about 10 GB and one restart), or a second Windows account, which is weaker but needs no Linux.
**To try:** does the worker reach WSL2 reliably from its Windows session?
**Measured on 2026-12-29** in a cloud session (4 cores) with `scripts/mineflayer_lab.sh`: one version takes about 20 s with the simulated server and 1 min
with Mojang's server (55 tests on 1.21.6), one test there 12 s. So a time limit of 10 minutes is enough for one version. Two tests with the simulated server fail
now and then on the untouched code too (2 of 24 runs): step 21b must repeat a failing test before it counts.

## Step 21b. Proof that a bug existed: built
Built on 2026-12-29 on branch `step-21b-bug-proof`; how to use it is in `docs/bug-proof.md`. Tried on the real mineflayer in a cloud session, with written answers in place of a
model: the reported bug #4147 was shown and fixed. A first test that only crashed while being set up was accepted by a tester that always says yes, so the PC now points
that out. Not tried: how well the PCs' models write such tests, and the Linux box. The plan it followed:

- A part may be marked **fixes a bug**. It then has two tasks: one writes only a new test, the next one only the fix.
- The worker runs the new test on the start commit. It must fail; the output is kept. After the fix the same test, unchanged, must pass.
  `gates.require_passed` asks for both results.
- The tester is shown the issue and the failing output and answers one question: is this the bug that was reported?
- Tests that already failed before the work are known from `baselines` and never count against the fix. A test that fails only sometimes is run
  three times and shown as unsteady.

## Step 22. Issue desk
**Now:** issues are not read anywhere.
- In the Build tab, a repo gets **Issues**. The coordinator reads public issues from GitHub without a token, slowly and cached, like `github_ref.py`.
  Without a token GitHub allows few requests per hour, so it reads new and changed issues only.
- A model puts each into a group and says why. Code checks what can be checked: a linked open fix, a version, a code sample.

| Group | When | What you can press |
|---|---|---|
| Fix now | a bot or a test can show it | **Make a plan** |
| Needs a player | feel, looks, anti-cheat, a real client | **Make a plan**, ends with a player test (step 23) |
| Needs information | no version, steps or error | **Write a question** (text to copy) |
| Skip | an open fix exists, or it is a question or a wish | **Move** to another group |

- You can move an issue at any time; your choice stays. Several picked issues become one plan each, worked through in your order.
- **One yes for a whole list:** you may approve several picked issues at once, with limits for all of them: hours, tries, and which checks. Each is still its own run, and nothing is published.
- The assistant gets one look, `issues`, and one card, "make a plan from issue 4147". Approving stays in Alerts.
- **Issue text is written by strangers.** It is data: marked as such in every prompt, never followed, no links opened, no code from it run outside
  the profile's separate place. A plan shows the issue's own words next to what the model made of them.
- **First tries in mineflayer,** as of 2026-12-29: #4147 (`bot.game.difficulty` is undefined) is fixed by hand, not sent: the test failed before
  on the 5 versions tried and passes after on all 28 (simulated), and the same on a real 1.21.6 server; look at the fix in a fork before sending it. To skip: #4160 and #4161, open fixes exist. Needs information: #3768.

**Decision:** only issues you name or filter (default), or all open ones. Mineflayer has about 450.

## Step 23. Forks and player tests
**Now:** the publisher pushes to a repo you own and opens the pull request there.
- A repo may have two addresses: **from** (the original, read only) and **to** (your fork). You make the fork on GitHub; the publisher's token covers
  only the fork. Everything `bare.py` refuses today stays refused.
- After pushing, the dashboard shows whether GitHub's tests passed on the fork. For mineflayer that is 28 Minecraft versions. Actions must be
  switched on once in the fork.
- **The pull request to the original is yours:** the dashboard gives you GitHub's page with the text filled in: the issue, the cause, the failing and passing
  test, and that AI helped. Nothing sends it for you. One open pull request per project at a time; the project's own rules on AI are shown first.
- **Player test:** a card with the branch, a start command for that PC, and at most five things to look at. **Works**, **Still broken** with a note, or
  **Later**. "Still broken" is one failed try, and the note goes to the developer as `payload.critique`. The card is an action item, so it needs a schema change.

## Steps 25 to 29. As smooth as the big coding agents, on your own PCs
Asked for on 2026-12-29. What makes those agents feel smooth is less the model than the way of working: they gather context, act, check the
result and repeat, and you can steer them at any moment ([Claude Code](https://code.claude.com/docs/en/how-claude-code-works)). Here a developer model gets a prompt,
may look things up four times, writes whole files once, and hears about the checks only in its next attempt.

| What they do | Here today | Step |
|---|---|---|
| Change, run a test, read the error, change again | one answer per attempt; the assistant can, developers cannot | 26 |
| Small edits instead of whole files | assistant only (`change_file`) | 26 |
| You can say something while it works | assistant only, between steps | 26 |
| Know which tests matter | a list with file and line (21a); every check always runs in full | 27 |
| Find the right place in a large repo | file names, plain search | 28 |
| Look things up in other repos and on the internet | documentation tool only | 28 |
| Use a strong model where it counts | reviews and plans only | 25 |
| Many at once | one task per PC; the parts of one repo run share one PC | 29 |

## Step 25. A place for a stronger model
**Now:** `repos.check_cloud` refuses every cloud model for work on a repo. Cloud models plan and review.
- **Only the question to the model leaves the PC.** The PC keeps the copy, the file limits, the checks and git, exactly as for its own model. The new part is a
  second `Runner` (`worker_node/runner.py`) that sends the prompt to the coordinator, which asks the provider. Keys never go to a PC.
- Allowed per repo, off at first, and only for a repo you mark as public. Private repos stay on your PCs. The approval card says so.
- **Used last:** a list may say "after two failed tries on a PC". Free cloud models can be used the same way, so this helps before you have any credit.
- Any provider with the usual interface works. Claude gets a connection of its own, because Anthropic describes its OpenAI-compatible one
  [as meant for testing](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk).
- **Money:** a price per million tokens, a limit per day and one in total. Each request reserves its largest possible cost before it is sent, and nothing is sent once a limit
  is reached. A provider that costs money is off until you set both limits.
- **Entrance exam:** ten bugs that are already fixed, such as #4147. The model gets the code from before the fix; the test decides. The result, with
  time and cost, stands next to the model's name. The same exam tells you which model on a PC is worth using (step 20).

**Decided on 2026-12-29:** paid models are allowed as a choice. The rule in `CLAUDE.md` says so: off until you set both limits, never needed, never used for a private repo's code.
**Order of building:** the spending limits first, then the connection.

## Step 26. Working in rounds
- Within one attempt a developer may change something, run a check and read the result, up to 12 rounds and 30 minutes. Today a failed check costs a whole attempt.
- Three requests are added next to `READ`, `SEARCH` and `LIST`: `CHANGE` (replace one place), `RUN` (a check of this run, by name, optionally one test) and `DONE`.
  A name that is not on the list is refused; no model writes a command.
- Rounds never decide anything. After `DONE` the full checks run on the commit as today, and `gates.require_passed` stays the only way through.
- Output is shortened to the first error and the last lines. Older rounds shrink to one line each, so a small model does not lose the task.
- Two rounds with the same error, and the prompt says so; three, and the attempt ends. That stops a model going in circles.
- **You can write to a running task.** The note is read before the next round. The dashboard shows each round in one line: "changed game.js, test failed: ...".
- After a restart the PC goes on from the last round: every round is a commit on the `wip/` branch.

## Step 27. Tests that fit themselves
- **Which tests:** first the new test, then those in the list of 21a, then everything once at the end. The order comes from which test files name or import the changed
  files, and from which files changed together in git's history.
- One study with two models on their own PCs reports that telling an agent which tests to look at cut broken tests by 70 percent, while telling it
  only to work test-first did not ([TDAD, 2026](https://arxiv.org/abs/2603.17973); small sample, read in a search result, not in full).
- **Unsteady tests:** a failing test outside the change is repeated three times, also on the start commit. Mineflayer has two of them.
- **Commands that repair themselves, up to a point:** if installing fails, the PC names the usual causes (wrong Node version, missing Java, no lock file) and suggests a
  changed command. You press **Save**; no model and no repo changes a command.
- **No tests at all:** the first part of a plan writes a few for what is about to change, and they must pass on the untouched code.
- **For you:** the assistant answers "which tests does mineflayer have for digging?" with names, files, lines and their last result.

## Step 28. Finding the right place, here and elsewhere
- **A map of the repo:** each PC keeps a list of functions and classes with file and line, and who uses them, per commit. A task gets the part around its words, cut to size, as
  [Aider does](https://aider.chat/docs/repomap.html). Python's own parser and plain patterns first; a parser library (tree-sitter) only after asking you.
- **The error leads:** file names and lines in an error or an issue are looked up before a model is asked, with the last commits that changed them.
- **Installed packages count as readable:** their source is already in the project's folder, in exactly the version that runs. Many mineflayer bugs come from
  `minecraft-data` or `prismarine-*`. This needs no internet.
- **Related repos:** the packages' own public repos and the project's issues, pull requests and releases: "was this reported or fixed before?" Read by the coordinator,
  slowly and cached. GitHub allows few searches per minute, and searching code needs a sign-in; so code is searched in a read-only copy on the PC.
- **The internet:** documentation pages of packages the project uses, and pages you name. A free general search needs a service with a key; you choose it.
- **What may go out:** words from public issues and package names. For a private repo nothing goes out unless you press **Search for this** and see the words.
- **What comes in is data.** Every find is marked with its address, never followed as an instruction, and no code from it runs. If a fix copies from elsewhere, the closing report
  names the source and its licence.

## Step 29. More PCs, more at once
- **A new PC says what it can do,** as it does today: model, memory, checks, tools. New: which programs it has (Node, Java, the Linux box) and how fast its model
  was in the exam. The task looks for the PC, so nothing has to be set up per PC in the dashboard.
- **A PC without a graphics card is useful:** it installs, runs tests, repeats unsteady ones and answers searches. Running checks apart from the PC that wrote the code
  also frees the graphics card for the next question.
- **Work moves between PCs:** today a repo run stays where it began, because the commits are only there. A PC would upload its `wip/` commits as one file (`git bundle`), checked
  against the commit names the coordinator knows, and another PC loads it. Then parts that do not depend on each other run on several PCs.
- **Setting up the next PC in a minute:** a profile can be saved to a file and opened in the panel of the next PC, where you read it and press **Save**. The dashboard shows which PC still
  lacks which project. Commands never come over the network.
- **Several issues at once:** one per PC, each with its own copy. This works with 21a as soon as two PCs have the project.
- **Two tries for a hard one:** two PCs with different models work on the same bug; the first whose test passes goes to review.

**Order:** 26 brings the most, because every other step gets better with it. 27 needs 21b. 28 can be built in halves: the repo itself, then the outside.
25 is worth it once the exam bugs exist. 29 is worth it once a list of issues is waiting (step 22).

## Step 24. New projects
**Now:** the Folders picker saves a run without a repo; a repo must exist before agents can work in it.
- In Build: **New project**, with a kind (web page, Python program, Node program, Minecraft bot) and a name. Agent Worker makes the folder in the repos
  folder after a yes on that PC: git, a start commit, an `AGENTS.md`, one passing test and a finished profile from step 21a.
- The idea goes to the planner, which asks at most three questions and writes "finished when" conditions. Each must name a check or a player test.
  You approve them with the plan.
- Default tools per kind are suggested, not switched on. Your own rules go into `AGENTS.md`; the dashboard can change it through a normal run.
- GitHub stays your choice: a button opens GitHub's page for a new repo. Nothing creates one by itself.

**Decision:** which kinds come first. Default: Python program and Node program, then the other two.

## After that
Two loops at once on one PC, `llama.cpp` for larger models, and limiting how long a review model thinks. They wait for
speed numbers from both PCs.
