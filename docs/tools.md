# Tools for the agents

A tool answers questions a developer model has while it works on a repo, such as "how is this function
called?". Tools speak MCP, the common standard for this, so tools other people made fit too. Every tool
starts switched off.

## Switch on the documentation lookup

1. **On the worker PC:** Agent Worker, step 6, **Add documentation lookup**. It uses Context7, a free online
   service. A key is optional; a free one from context7.com allows more questions.
2. **In the dashboard:** tab **Settings**, **Tools**, tick the repo.
3. Start a **new** run or hand off a plan. The approval card in Alerts names the tools.
4. Afterwards the developer's result says what it looked up ("The developer first looked at: docs ...").

Tools work only in runs on a repo, and only for the developer. Text runs have no lookups.

## Add another tool

In step 6, **Add another tool**: a web address (`https://...`), or a program with its arguments, such as
`npx -y some-mcp-server`. The panel asks it what it can do. Tick the functions you want.

- Only functions that their maker marks as read-only can be ticked. That mark is the maker's word, not a
  proof. Tools that change something need an approval step that does not exist yet.
- **A program runs under your Windows account and can do what you can do.** Add only ones you trust.
- Its key is stored encrypted for your Windows account. A program gets it as the variable you name, and
  gets no other token of the worker. An address gets it as a header.

## What protects you

| Lock | Who opens it | Where |
|---|---|---|
| Installed, functions ticked | the PC's owner | the panel on that PC; never over the network |
| On for this repo | the operator | dashboard, Settings, Tools |
| Part of the approved run | the operator | the approval card; part of its digest |

- Switching a tool off counts from the next task on, also for runs approved with it.
- Questions leave the PC. The model is told to keep code, names and keys out, a question that looks like it
  holds a key is not sent, and questions are short. But a model writes them, so leave tools that send
  questions out switched off for a repo that must stay private.
- Answers are cut at 12,000 characters and are marked as data, not instructions. The developer still has to
  pass the checks and reviews.
- What the model reads about a function is the description you saw when you added the tool. If its
  maker changes it later, remove the tool and add it again.
- A tool that does not answer never fails a task. The model is told to go on without it.
