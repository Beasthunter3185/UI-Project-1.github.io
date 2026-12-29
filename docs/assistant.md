# The Ask tab, project rules, and correcting finished work

## Ask (`assistant.py`, `routes/assistant.py`, `dashboard/assistant.js`, schema v29)

Ask in your own words. A model from the **assistant** list (Settings > Models; without one, the planner's list) answers and may add
one command from a fixed list. Code, not a model, decides whether the command is allowed and runs it.

| Kind | Commands | What happens |
|---|---|---|
| Looks | `list_runs`, `show_run`, `why_stopped`, `needs_you`, `pcs`, `limits`, `model_tests`, `list_plans`, `list_repos`, `help` | read at once; shown under the answer |
| Looks on a PC | `list_folder`, `read_file`, `search` | a PC reads it, as soon as it is free. At most 6 looks per message |
| Cards | `draft_plan`, `copy_plan`, `fill_run`, `start_run`, `fix_run`, `stop_pc_work`, `unblock`, `remove_run` | a card with a button; nothing happens before you press it |

- The button calls the normal route from your browser, so passkeys apply as everywhere. The card's text comes from the checked fields
  and the database, never from the model.
- There is no command for approving a plan, accepting a review, publishing, keys, permissions, removing a PC or turning compute on.
- A card that cannot be used now is not shown: the model is told why and answers in words. Asking for the same thing twice gets one reminder.
- What it reads about a repo that does not allow cloud models goes only to a model on your PC. A cloud model is told that something was
  left out.
- `GET /assistant/chats` also counts `answers` and `malformed` commands. If many are malformed, use a better model.
- Chats stay until you remove them. A cloud answer does not use the planner slot. If every model is at its limit, the answer fails and says so.

### Repos and folders (`desk.py`, `worker_node/desk.py`)

Ask "What repositories do I have?", "What is in practice?" or "Where is add used?".

- **Repos** you added under Settings > GitHub are read at the newest commit of their main branch. Your unsaved changes are not seen.
- **Other folders** are allowed on the PC itself: Agent Worker, step 8, with a name for each. A whole drive, your whole user folder, hidden
  folders and those of Windows are refused. The dashboard knows a folder's name, never where it is.
- Hidden files, links, `.env`, key files and files called password or wallet are left out everywhere, also when asked for by name.
- What is read there goes only to a model on your PCs, unless the repo allows cloud models. So put a PC's model in the assistant's list too;
  for such questions it is asked first.
- The PC must be on, with compute on, and does one thing at a time. If none is free within 3 minutes, the answer says so.
  Reading files and the steps in a copy need no model: a PC does them also while Ollama is closed or the graphics card is busy.
- If every cloud model is at its limit in the middle of the work, it waits up to 5 minutes and goes on with the same step. A model on your PC in
  the assistant's list has no such limit.
- After the answer, the chat keeps at most 4,000 characters of each thing it read.
- **Set the context size** in Agent Worker, step 2 (for example 16384). Without it a prompt stays at 8,000 characters, too little to read files.

### Changing files (`permits.py`, `workspaces.py`, `worker_node/workspace.py`, `dashboard/permits.js`)

Ask "Fix add in practice and run the tests". It reads what it needs, and before the first change **a window asks you**: **Allow once**,
**Allow for this chat** or **No**. The window says which PC, which repo and which file, and shows the text. The system writes it, never the model.

- It works in **a copy**: a branch of its own on your PC, `wip/<id>/assistant`. Your folder stays as it is.
- Changing files and running checks are asked for separately. A check runs the project's code, also what the model just wrote, with your
  Windows account, and only on a PC where you allowed checks (Agent Worker, step 4).
- Allowing needs your passkey. **No**, **Stop** and **Throw away** do not. Without an answer for 10 minutes, nothing is done.
- Speaking never allows anything. In a live talk he says that something needs your hand, and the window waits on the screen.
- Below the chat you see what it changed, line by line, whether the check ran after the last change, and what was asked and done.
  If an existing test was changed, it says so in red.
- **Keep** merges it into your folder. It refuses, and changes nothing, if your folder is on another branch, if something of yours is in the way,
  or if the same lines have changed since. **Throw away** deletes the copy.
- Changes are kept or thrown away before their chat can be deleted.
- Only repos you added can be changed, not the other folders. It may not touch `.env`, key files or anything under `.github/`.
- Nothing is sent to GitHub. Do that yourself after Keep.
- Both PCs need the newest worker; an older one only looks.

### Working on its own (`assistant_work.py`, `suggestions.py`)

Ask for something of several steps: "Find out why pytest fails in practice, correct it and check it." It writes a to-do list, then looks,
changes and checks until it is done. You see the step it is at, its list with ticks, and everything it did. **Stop** ends it at once.

- It stops by itself after 25 steps, 15 minutes (waiting for your answers does not count), a check that failed 3 times in a row, or 3 changes in
  a row that were not made. Then it says what is done and what is not. Write "go on" to give it another round.
- A plain question gets 6 looks, as before.
- Each step gets a short prompt: your message, the list, and the last 4 results whole. That helps small models keep their aim.
- Each step is one request to a model. With free cloud models, 25 steps are 25 requests of the day's allowance.
- For bigger work, a plan or a run is still better: there, other models test and question the result.
- **Suggestions** stand in the empty chat, at most three: changes nobody decided on, a stopped run, a check that failed before work began,
  finished work that is not on GitHub. They come from the records, not from a model, and nothing starts until you press.

### A second model that thinks ahead (`assistant_lead.py`)

Under Settings > Models there are two lists: **Assistant (Ask tab), does the steps** and **Assistant, thinks ahead**. Put a model of your PC first in the
first one and a strong free cloud model in the second one. Then a long piece of work costs one or two cloud requests instead of one for each step.

- Your PC's model starts. When it writes a to-do list, the second model gets your message, that list and the last results, and writes a better
  list and a piece of advice. A plain question never asks it.
- When a check fails twice in a row it is asked once more. After that the PC's model has three new tries.
- You see "Planned by ..." and "Got help from ...", with the advice. It cannot use a command, change a file or ask for a permission.
- **A cloud model there gets nothing about a repo that does not allow cloud models, also not your own words.** The same holds if your message
  names no repo and nothing was looked at yet, while some of your repos stay on the PCs. Name the repo in your message.
- If it is at its limit, off or not allowed, the PC's model goes on with its own list, and the answer says why.
- It may also be a larger model of your PC, for example as the second entry for private repos.
- An empty list: everything works as before.

### Looking at the app it built (`worker_node/apps.py`, `page_probe.py`, `worker_app/app_setup.py`)

Ask "Start the app and see whether the login page works." After your yes it starts the app in its copy, opens it in a hidden browser, clicks through
the steps, and reads what is on the page and which errors it has. You see a picture under **Show the app**. Then the app is ended.

Set it up once on the PC that has the repo:

1. The browser part, in PowerShell from the project folder. It uses the Edge that Windows already has:
   ```
   python -m venv "$env:LOCALAPPDATA\AgentBrowser\env"
   & "$env:LOCALAPPDATA\AgentBrowser\env\Scripts\python.exe" -m pip install -r worker_node\requirements-browser.txt
   ```
2. In Agent Worker, step 9: choose the repo, write the command that starts it (such as `npm run dev`) and the port it answers at.

- **It runs code a model wrote, with your Windows account.** The copy is no wall against that. A container or Windows Sandbox would be.
- The command stays on that PC. The dashboard knows only that this repo may be started. A model can neither see nor change it.
- The browser opens only that port on that PC. Fonts, pictures or programs from the internet are not loaded, and the answer says so.
- The app gets no keys from the worker, and an empty user folder. If it needs settings, give it a start script of its own.
- `node_modules` of your own folder is used, so run `npm install` there once. For Python, name the Python that has the packages:
  `C:\envs\site\Scripts\python.exe app.py`.
- The port must be free: close your own copy of the app first. An app gets 60 seconds to start and 60 to be looked at.
- Steps are only: open a path, click a text, fill a field, press a key.
- The newest picture is kept until you decide on the changes or delete the chat.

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
