# Use the apps after the first setup

The USB stick is needed only to install or update. After that the apps are on the PC, and you can take
the stick out. First-time setup is in `docs/worker-app.md`, sign-in in `docs/sign-in.md`.

Tailscale must be connected on the PC for all three apps.

## Open them

Press the Windows key and type the name, or use the desktop icon if you chose icons in the setup.

| App | What it is for | How often |
|---|---|---|
| **Agent Command Center** | The dashboard: plans, approvals, PCs, publishing | Whenever you want to see or decide something |
| **Agent Worker** | This PC's own settings: model, hours, pause | Only to change something |
| **Agent Publisher** | Sends finished work to GitHub | Before you press Publish |

Opening an app that already runs does not start a second one. Agent Worker and Agent Publisher show
their window again; Agent Command Center opens the dashboard.

## A normal session

1. Check that **Agent Worker** says **Ready for work**. If it says **Ready, compute off**, open the
   dashboard, tab **Nodes**, and press **Turn compute on**.
2. Open **Agent Command Center**. In **Build**, say what you want built. **Start now** starts a small task;
   **Plan it first** makes a plan, which you approve in **Alerts**. Confirm with your passkey when asked.
3. When it is finished, read the **Closing report** in **DAG & Loops**, above all "Not tested". If something is wrong, open **Something is
   wrong with it** there, say what, and press **Start the fix**.
   Unsure what is going on? Ask in **Ask**, for example "Why did my last run stop?". Nothing happens without your press.
4. To publish, open **Agent Publisher**, paste the GitHub token unless it is remembered, and press
   **Start**. Then use **Settings > GitHub** in the dashboard.
5. When you are done, close Agent Publisher. The worker may keep running.

## After a restart of the PC

- **The worker** starts by itself only if **Start when I sign in to Windows** is ticked in its window. It
  starts after you sign in, not before.
- **Compute is off again**, on purpose. Turn it on in **Nodes**. For a night, use **After a restart, turn
  compute back on for the next ... hours** there, before you leave.
- **The publisher** never starts by itself. The address, folder and publisher token are still filled in.

## Close, pause or stop

| You want to | Do this |
|---|---|
| Close the worker's window | Just close it. The worker keeps running |
| Take no new work on this PC | **Pause this PC** in Agent Worker |
| Stop work on every PC | **Stop PC work** in the dashboard. It does not stop cloud models |
| Stop the worker completely | In PowerShell: `& "$env:ProgramFiles\AgentCommandCenter\Worker.exe" --quit` |
| Stop publishing | Close Agent Publisher. A request that has started is finished first |
| End this PC's access | Dashboard, **Nodes > Roles and access > Shut out this PC** |

## Change something

- **Model, hours, repo folder:** in Agent Worker, then **Save**.
- **Dashboard address:** in PowerShell, `& "$env:ProgramFiles\AgentCommandCenter\CommandCenter.exe" --setup`
- **Coordinator or name of this PC:** Agent Worker, **Connect again with a new code**, then approve it in **Nodes**.
- **GitHub token expired:** make a new one with the button in Agent Publisher. The permissions are in
  `docs/github-publishing.md`.

## Open the dashboard on another device

A phone, tablet or other computer needs no setup file. Install Tailscale, sign in with the same account and
open the dashboard's `https` address in the browser. For its own passkey, press **Get a code for another
device** under **Settings > Sign-in and passkeys** on a device that already has one.

## Update or remove

- **Update:** run the new `CommandCenterSetup.exe`, from the stick or a download. It stops the worker and the
  publisher first, and keeps settings and access. Open Agent Worker again and turn compute on.
- **Add or leave out an app:** run the setup again. To take an app away, uninstall first.
- **Remove:** Windows **Settings > Apps > Installed apps > Agent Command Center**. This also forgets the
  worker's and the publisher's settings and tokens on that PC. Then shut the PC out in **Nodes**.

## If it does not work

| What you see | What to do |
|---|---|
| The dashboard does not open | Check that Tailscale is connected, and that it is signed in with your account |
| Agent Worker stays on **Connecting** | Check Tailscale, then the log at the bottom of its window |
| **Ready for work**, but nothing happens | Look at **Hours** and at **Nodes**: outside its hours, on battery, or while a game uses the graphics card a PC takes no new work |
| Agent Worker says **Refused** | The PC was shut out. Use **Connect again with a new code** |
| A publish request waits, then fails after 10 minutes | Agent Publisher was not running, or its folder does not hold the repo |
