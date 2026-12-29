# Add a PC with the worker app

One setup file for every Windows 11 PC, with an NVIDIA or AMD card. It holds no token, key or address,
so the USB stick may get lost.

## Update the coordinator first

The coordinator needs this version (schema 21). Back up `state.db`, then update and restart it as usual.
PCs that use the shared `WORKER_AUTH_TOKEN` keep working.

## Build the setup

Once, on a Windows PC with Python and Inno Setup 6 (`winget install --id JRSoftware.InnoSetup -e`):

```
python apps/worker/build.py
```

Copy `dist\CommandCenterSetup.exe` to the stick; it needs nothing else. Build it again after changes to `worker_node/`,
`worker_app/`, `voice_lab/`, `publisher/`, `apps/` or `coordinator/`. It contains your project's code, which is private for now.

## On each PC

1. Run `CommandCenterSetup.exe` from the stick. Windows warns that the publisher is unknown, because
   the file is not signed: choose **More info**, **Run anyway**. Choose the worker, the
   dashboard, or both. Add the publisher on the one PC that sends work to GitHub
   (`docs/github-publishing.md`); it needs Git.
2. The control panel opens. Install what is missing with its buttons, and sign in to Tailscale.
3. Choose a model. The suggested one is the largest that fits the graphics memory.
   **Context** is how much the model can hold; see "Context size" in `worker_node/README.md`.
4. **Find it for me**, then **Ask to join**. Both screens show a code.
5. In the dashboard, tab **Nodes**: compare the code, choose the PC's roles, let it join.
6. Turn compute on for the PC in the dashboard.
7. For work on repos: **Choose folder** in step 5 of the panel, tick the box below it, **Save**. Choose the
   folder that holds your repos; if you choose a repo itself, the folder around it is used.
8. Optional: add tools in step 6 of the panel (`docs/tools.md`), choose a voice and switch on listening in step 7 (`docs/voice.md`), and allow
   the assistant to read folders in step 8 (`docs/assistant.md`).
9. Optional: for a repo with its own tests (`npm test` and the like), or with code of strangers, fill in step 10, **Projects**
   (`docs/projects.md`).

Opening **Agent Worker** again brings the panel back. Closing the panel does not stop the worker; use
**Pause this PC** for that. An update is the same setup again: a running task goes back in the queue
and the settings stay. Removing it is done in Windows' list of apps.

## What the PC decides by itself

- It takes no new task while it runs on battery, outside its hours, or while other programs leave too
  little graphics memory for its model. A task that has started is finished.
- With each heartbeat it reports free graphics memory, processor, memory and disk. The dashboard
  shows them; they do not change which PC gets a task.

## Access

- The PC makes its own token and sends only its SHA-256. The code on both screens is made from that
  and from a number the coordinator chose. Requests expire after 15 minutes, at most 5 are open.
- A PC's token works for that PC only. Once a PC has its own, the shared token no longer works for it.
- **Shut out this PC** (Nodes, Roles and access) ends its access at once and requeues its work.
- When every PC has joined this way, set `WORKER_AUTH_TOKEN=off` and restart the coordinator.
- The token is stored encrypted for the Windows account (DPAPI). Programs under the same account can
  still read it. That includes tests an agent wrote, so leave repo work off on a PC where that matters.

## If it does not work

- **No coordinator found:** Tailscale must be connected on both sides, and the coordinator updated.
- **Log:** at the bottom of the panel, or `%LOCALAPPDATA%\AgentWorker\worker.log`.
- **Compute stays off after a restart:** on purpose. See "overnight" in `docs/long-runs.md`.

## Not in this version

- The worker starts when you sign in to Windows, not before.
- It runs under your account, not under a separate limited one.
- The coordinator itself is not in the setup.

## Taking a PC out of service

Close its worker, then press **Remove** under the PC in **Nodes & Tok/s** (Roles and access). The PC is shut out and
hidden, and its history keeps its name. It is refused while the PC is online, holds a task, or an unfinished repo run can
only go on there; the message names those runs. If finished work in its repo folder was not published from here, the
question says so.

**Removed PCs** below the list shows what was removed. **Restore** lists a PC again, still shut out: it works again once
it has asked to join and you let it. Behind sign-in, both need your passkey.
