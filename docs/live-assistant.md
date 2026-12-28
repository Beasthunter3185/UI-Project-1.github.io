# Plan: an assistant that talks, looks around and works

Asked for by the operator on 2026-12-28. Steps 10 to 17 are commits on branch `step-10-voice`; the table says what is built.

**The aim:** the Ask tab becomes something like Claude Code. It answers "what repositories do I have?", walks through folders you
allowed, changes files, runs tests and suggests things. When it needs permission, a window asks. On the phone you can talk
to it; on the PCs you type. The work is done by your PCs and free cloud models. The phone stores nothing.

## What changes in principle
Today the assistant only looks; every action is a card you press, and no shell commands exist. Now it may act by itself **inside a
workspace**: a copy of the repo on its own branch, like the ones runs use. There it may read, write and test freely, because
nothing there touches your files. Everything that leaves the workspace asks first.

| It wants to | Asks? |
|---|---|
| list repos and allowed folders, read files in them | no |
| write, delete or rename in its own workspace, run the fixed checks there | once per chat |
| bring the result into your folder, or change a file outside a repo | every time, with the changes shown |
| install a program, use an address on the internet that is not on the list | every time |
| read keys, passwords or folders you did not allow; publish; change permissions | never |

The window shows what will happen, built by code from the checked fields and never from the model's words: **Allow once**,
**Allow for this chat**, **No**. It names the PC, the folder and the files. Unanswered requests expire after 10 minutes.

## Steps
| Step | What you get | Size | Needs |
|---|---|---|---|
| 10 | The voice: lab, tuning, your own sample, the larger voice on the laptop | built, to be tried | nothing |
| 11 | He speaks: the laptop's voice reads answers aloud (`docs/voice.md`) | built, to be tried | 10 |
| 12 | It knows your repos and may look into allowed folders (`docs/assistant.md`) | built, to be tried | nothing |
| 13 | Live mode in the phone's browser, with the orb (`docs/voice.md`) | built, to be tried | 11 |
| 14 | The phone app (`docs/live-mode.md`) | built, to be tried | 13 |
| 15 | The permission window, and changing files in a workspace (`docs/assistant.md`) | built, to be tried | 12 |
| 16 | It works on its own through several steps, and suggests (`docs/assistant.md`) | built, to be tried | 15 |
| 17 | Diagnostics: starts the app, looks at it with Playwright (`docs/assistant.md`) | built, to be tried | 15 |

### 12. Repos and folders
- New looks: `list_repos`, `list_folder`, `read_file`, `search`, each limited in size. A PC answers, as it does for plans today
  (`worker_node/planning_looks.py`).
- **Folders are allowed on the PC itself**, in the worker's panel, never from the phone or the dashboard. Hidden folders, `.env` and
  key files are always left out.
- What is read from a private repo or folder goes only to a model on your PCs. A cloud model hears that it is private.
- **Try it:** "What repositories do I have?", "What is in practice?", "Where is add used?"

### 15. The permission window and file changes
- A chat gets a workspace on one PC when it first wants to change something. You see the changes as in a run.
- **Keep** merges the branch into your folder, only if nothing of yours is in the way. **Throw away** removes the workspace.
- Every request, answer and change is kept in a list that cannot be edited.
- From the phone, allowing something needs your passkey, like every change today.

### 16. Working on its own
- A loop of look, change, check, look again, until it is done or a limit is reached: 25 steps, 15 minutes, 3 failed checks in a row.
  **Stop** ends it at once. It says what it is doing at each step.
- Small models lose their way in long sessions. So each step gets a fresh, short prompt: the goal, a to-do list kept by code, and the last results.
- Bigger work is still handed to a plan or a run, with tester and contrarian. Free cloud models take part under the same rules as today.
- **Suggestions** come from facts (a failing check, work that was never merged, a file that keeps failing), at most three at a time, never as interruptions.

### 17. Diagnostics and a test environment
- For a repo you write once how it starts, such as `npm run dev`, on the PC. The model can press that button but not change it.
- Playwright opens only that address, takes screenshots, reads errors in the page and clicks through steps the model writes.
- **This runs code a model wrote.** A folder of its own is not a wall: such a program can do what your Windows account can do. The real
  answer is a container or Windows Sandbox. That is a decision for you (below).

### 11, 13 and 14. Voice, live mode and the phone app
They have a plan of their own: `docs/live-mode.md`.

## Decisions for you (default first)
| Question | Default | Other choice |
|---|---|---|
| Order | as in the table: talk early, build trust before it works alone | changes to files (15) before live mode (13) |
| Where model-written programs run | your account, as the checks do today, only after you allowed it for a repo | a container (Docker) or Windows Sandbox: safer, one more thing to install |
| Changes to files outside a repo | not possible | possible, each one shown and pressed |

## What stays
Zero running costs. Text from files, web pages and reviews is data and never gives orders. Private code stays on your PCs. Keys are never
shown to a model. The assistant never approves a plan, publishes or changes permissions.
