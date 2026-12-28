# Plan: an assistant that talks, looks around and works

Asked for by the operator on 2026-12-28. **A plan, not built**, except step 10, which comes first. One branch per step.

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
| 11 | It knows your repos and may look into allowed folders | medium | nothing |
| 12 | The permission window, and changing files in a workspace | large | 11 |
| 13 | It works on its own through several steps, and suggests | large | 12 |
| 14 | Diagnostics: starts the app, looks at it with Playwright | large | 12 |
| 15 | Talking on the phone | large | 10, best after 11 |

### 11. Repos and folders
- New looks: `list_repos`, `list_folder`, `read_file`, `search`, each limited in size. A PC answers, as it does for plans today
  (`worker_node/planning_looks.py`).
- **Folders are allowed on the PC itself**, in the worker's panel, never from the phone or the dashboard. Hidden folders, `.env` and
  key files are always left out.
- What is read from a private repo or folder goes only to a model on your PCs. A cloud model hears that it is private.
- **Try it:** "What repositories do I have?", "What is in practice?", "Where is add used?"

### 12. The permission window and file changes
- A chat gets a workspace on one PC when it first wants to change something. You see the changes as in a run.
- **Keep** merges the branch into your folder, only if nothing of yours is in the way. **Throw away** removes the workspace.
- Every request, answer and change is kept in a list that cannot be edited.
- From the phone, allowing something needs your passkey, like every change today.

### 13. Working on its own
- A loop of look, change, check, look again, until it is done or a limit is reached: 25 steps, 15 minutes, 3 failed checks in a row.
  **Stop** ends it at once. It says what it is doing at each step.
- Small models lose their way in long sessions. So each step gets a fresh, short prompt: the goal, a to-do list kept by code, and the last results.
- Bigger work is still handed to a plan or a run, with tester and contrarian. Free cloud models take part under the same rules as today.
- **Suggestions** come from facts (a failing check, work that was never merged, a file that keeps failing), at most three at a time, never as interruptions.

### 14. Diagnostics and a test environment
- For a repo you write once how it starts, such as `npm run dev`, on the PC. The model can press that button but not change it.
- Playwright opens only that address, takes screenshots, reads errors in the page and clicks through steps the model writes.
- **This runs code a model wrote.** A folder of its own is not a wall: such a program can do what your Windows account can do. The real
  answer is a container or Windows Sandbox. That is a decision for you (below).

### 15. Talking on the phone
- The microphone button is on the phone only; PCs keep typing. Your words become text on a PC, the answer is spoken by the voice you made.
  Speech to text runs there too (Parakeet or Whisper, both free; to be measured).
- **Talking never allows anything.** "Yes" in the room could come from a video. Permission is always a press.
- Speaking starts with the first sentence, not with the finished answer, and stops as soon as you talk.
- The sound is passed on and never stored. The microphone works because the dashboard already has an `https` address.
- **App:** the dashboard can already be added to the home screen and then looks like an app. An APK could follow; it adds a build to
  maintain and has to be proven to work with passkeys.
- Where it can disappoint: the thinking, not the voice, takes the time. A free cloud model answers in seconds; a PC that is busy
  with a run makes you wait. So a talk uses a small, quick model first.

**Which PC speaks:** the laptop, with the larger voice, if the speed test says it can. The voice runs beside the worker with a switch of its own,
connects outward only, and gets one finished sentence at a time. Is it off or busy, Pocket TTS on the main PC speaks, or there is only text.
Its graphics memory (12 GB) is shared with the review model, so the test decides between the small voice, unloading that model while you
talk, and a smaller review model.

## Decisions for you (default first)
| Question | Default | Other choice |
|---|---|---|
| Order after the voice | 11, 12, 15, 13, 14: talk early, build trust before it works alone | 11 to 15 in order |
| Where model-written programs run | your account, as the checks do today, only after you allowed it for a repo | a container (Docker) or Windows Sandbox: safer, one more thing to install |
| Changes to files outside a repo | not possible | possible, each one shown and pressed |
| The phone | web app on the home screen | an APK |
| Voice when no PC is on | text only | the phone's own voice |

## What stays
Zero running costs. Text from files, web pages and reviews is data and never gives orders. Private code stays on your PCs. Keys are never
shown to a model. The assistant never approves a plan, publishes or changes permissions.
