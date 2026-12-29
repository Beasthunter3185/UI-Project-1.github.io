# Projects with their own tests

For repos whose tests are more than plain `pytest`, and for code of strangers, such as `PrismarineJS/mineflayer`. Everything is set in **Agent Worker** on the PC,
step 10. The dashboard and the models learn only the names of the checks, such as `project:test`.

## Set one up
1. The repo must be in the PC's repos folder (step 5) and added in the dashboard (Settings, GitHub). Tick "Let agents change these repos and run their tests".
2. In step 10 choose the repo and press **Suggest commands**. The PC reads `package.json`, `pyproject.toml`, `Cargo.toml` or `go.mod`, counts the tests it finds, and shows what the
   project's own pipeline on GitHub runs.
3. **Read the commands,** change them if needed, choose where they run, and press **Save, install and try it**. Each check runs once on the newest commit; the result is shown with its time.
4. In the dashboard the repo's own checks are now offered, and ticked, for a new run or plan.

A check is one line: `name = command`. Put `*` before the name if it runs no tests, as a linter does. Without the star, a check that ran no test counts as an error, never as
passed. It understands the results of mocha, jest, vitest, node, pytest, cargo and go. There is no shell in your Windows account, so `&&` and `|` work only in the Linux box.

**For mineflayer:** install `npm install --no-audit --no-fund`; checks `*lint = npm run lint` and
`quick = npm run mocha_test -- --retries 3 -g "mineflayer_internal 1.21.6v"` (24 s in a cloud session). The suggested `npm test` runs all 28 Minecraft versions, with real servers.

**One test file** (optional): the command that runs a single test file, with `{file}` where its path goes, such as `npx --no-install mocha --exit {file}`. It is needed for parts that fix a bug
(`docs/bug-proof.md`). When you save, it is tried once on a small test file of the project; if that shows "cannot run", the command does not fit.

## Where it runs
- **In the separate Linux box** (for code of strangers): a small Linux system inside Windows, called AgentBox, that sees none of your drives and cannot start Windows programs. The code runs there as a user
  without rights. The panel checks this before it accepts a project, and again before every check.
- **In my Windows account:** the code can reach everything you can. Only for code you trust, such as your own.

The box needs WSL. If it is missing, open PowerShell as administrator, run `wsl --install --no-distribution`, and restart Windows. Then press **Set up the separate Linux box**; it downloads Ubuntu, Node,
Python, Java and git, about 5 GB with a few projects.

**What the box does not stop:** its programs can use the internet and reach other devices in your home network, and use processor and memory. A gap in Windows' own separation would also get past it.

## What a task may do
- It never installs. If its commit has other package lists than the installed ones, the check's output says so; press **Install and try again**.
- It cannot change the files that say what the checks mean (`package.json`, lock files, test settings). A model that tries is told so and tries again.
- It is told which checks will run, and which existing tests are about its files, with file and line. That list is read from the repo and stays on the PC.
- A run with these checks goes only to a PC that has all of them. Set up the project on a second PC to use both.

## If something does not work
- **"not installed on this PC":** the commands were changed or the installation failed. Press **Install and try again** and read "What it said".
- **"no PC offers project:...":** the PC with this project was removed, or its worker has not connected since you set it up.
- **To remove it:** **Remove** deletes the commands and the installed copy, not your repo. The box itself goes with `wsl --unregister AgentBox`, which deletes everything in it.
