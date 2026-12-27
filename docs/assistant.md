# The Ask tab, project rules, and correcting finished work

## Ask (`assistant.py`, `routes/assistant.py`, `dashboard/assistant.js`, schema v27)

Ask in your own words. A model from the **assistant** list (Settings > Models; without one, the planner's list) answers and may add
one command from a fixed list. Code, not a model, decides whether the command is allowed and runs it.

| Kind | Commands | What happens |
|---|---|---|
| Looks | `list_runs`, `show_run`, `why_stopped`, `needs_you`, `pcs`, `limits`, `model_tests`, `list_plans`, `help` | read at once, at most 4 per message; shown under the answer |
| Cards | `draft_plan`, `copy_plan`, `fill_run`, `start_run`, `fix_run`, `stop_pc_work`, `unblock`, `remove_run` | a card with a button; nothing happens before you press it |

- The button calls the normal route from your browser, so passkeys apply as everywhere. The card's text comes from the checked fields
  and the database, never from the model.
- There is no command for approving a plan, accepting a review, publishing, keys, permissions, removing a PC or turning compute on.
- A card that cannot be used now is not shown: the model is told why and answers in words. Asking for the same thing twice gets one reminder.
- What it reads about a repo that does not allow cloud models goes only to a model on your PC. A cloud model is told that something was
  left out.
- `GET /assistant/chats` also counts `answers` and `malformed` commands. If many are malformed, use a better model.
- Chats stay until you remove them. A cloud answer does not use the planner slot. If every model is at its limit, the answer fails and says so.

## AGENTS.md: rules every role gets (`project_rules.py`)

Put a file `AGENTS.md` in the root of a repo and commit it. The planner, the developer and the reviewers get it in their prompt, from the
commit or branch the run starts from. Only the first 4,000 characters are used, and the text says so when it was cut. It is advice: it
cannot widen the files a part may change, the checks, the tools or who may read the repo.

## A planner that looks into the repo (`repo_looks.py`, `worker_node/planning_looks.py`)

- In a plan with one repo, the planner may ask to read files, search or list a folder, up to 3 times 5 requests per message. A PC with
  that repo answers from the newest commit; unsaved changes are never read. Under the message stands what was looked at.
- Files whose names say that they hold secrets (`.env`, `*.pem`, `*credential*` and such) are never shown.
- If no such PC is free within 3 minutes, the planner answers without. A PC busy with a long step may cause that.
- **Who sees the code:** a cloud model only if the repo allows it: Settings > GitHub, "Cloud models may read this repo's code". Letting a
  plan's *chat* out does not let its code out: such a plan gets no looks and no AGENTS.md at all, also on the PC, because the PC's answer
  could quote the code into that chat.
- The contents are erased from the database once the message is answered.
- A PC says how long a prompt may be with `WORKER_CONTEXT_TOKENS`. Without it a planning prompt on a PC stays at 8,000 characters, which
  leaves little room for files.

## Questions with a suggested answer

A planner gives each open question the answer it would take. **Take it** (or **Take all of them**) writes "Decided: ..." into "Must stay
true" of every part. So the agents are told, you see it on the approval card, and you can edit it.

## Closing report and correcting finished work (`closing_report.py`, `fix_run.py`)

- `GET /runs/{id}/report` (null until the run is finished): what changed, checks, reviews, and what was **not** tested. Code writes it from
  the records. It is on the run's page and in `summary.md`. A test that failed before the run and passes now stands under Checks, not as a
  warning.
- **Something is wrong with it** (`POST /runs/{id}/fix` `{text, chain_reviews?}`, needs a passkey) makes a new run with your words, the old goal, the last
  review and the same models. On a repo it starts from the finished commit, on the PC that has it, with the same checks, and may change
  any file. A text run gets the finished text. The finished run is never changed. `runs.fix_of` names it.
- The new run is named after your words. Reviews are as in the corrected run unless you change the tick box.
- If what you call wrong is right already, the fix is one new test that proves it. Reviewers of repo work are told how the checks stood
  before and that existing tests may not be changed.
- A repo run whose parts were never combined has no single result, so it cannot be corrected this way.
