# Publish agent work to GitHub

Finished work can go to GitHub as its own branch, with a draft pull request. You start each one with a
click, and you merge it yourself on GitHub.

| Part | Does | Holds |
|---|---|---|
| Dashboard, **Settings > GitHub** | You register repos and press Publish | no GitHub token |
| Coordinator | Stores the request and the result | no GitHub token |
| Publisher (**Agent Publisher**, on the PC with the repo) | Pushes the branch, opens the pull request | the GitHub token |

## Set up once

1. **GitHub token.** On GitHub: Settings > Developer settings > Fine-grained tokens. Choose **Only select
   repositories** and pick one repo. Permissions: **Contents: Read and write** and **Pull requests: Read
   and write**. Nothing else. Give it a short expiry.
2. **Publisher token.** Make a third random token and set it as `PUBLISHER_AUTH_TOKEN` where the
   coordinator runs, then restart the coordinator. It must differ from the other two.
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`
3. **Repo folder.** The PC needs a clone of the repo directly under `WORKER_REPOS_ROOT`, and its main
   branch must be up to date with GitHub.
4. **Protect `main`** on GitHub (Settings > Rules > Rulesets) so that it changes only through a pull
   request. The publisher never pushes to it, but the token itself could.

## Start the publisher

Install it with `CommandCenterSetup.exe` (`docs/worker-app.md`): choose the type with the publisher. Open
**Agent Publisher**, fill in the coordinator address, the publisher token, the repo folder and the GitHub
token, and press **Start**. Leave the window open or minimized; closing it stops publishing, after the
request at hand is finished.

The address, the folder and the publisher token are saved, both tokens only encrypted for your Windows
account. The GitHub token is saved only if you tick **Remember**. Leave that off on a PC where agents run
tests: those run under the same account and could read it.

### Without the setup

Use its own PowerShell window. Do not load the worker's settings there, and do not put the GitHub token
in the worker's settings file.

```powershell
cd "$HOME\Desktop\UI Project Local"
$env:COORDINATOR_URL = "http://127.0.0.1:8000"
$env:PUBLISHER_AUTH_TOKEN = "<the publisher token>"
$env:PUBLISHER_REPOS_ROOT = "$HOME\agent-repos"
.\.venv\Scripts\python.exe -m publisher
```

It asks for the GitHub token and keeps it in memory only.

## Use it

1. **Settings > GitHub:** press **Choose folder** and pick the repo's own folder (Chrome or Edge, on the PC that
   has it); the address, name and main branch are filled in. Or type them. Save, then press **Check connection**. This signs in for
   writing but sends nothing.
2. Run a plan for that repo until it is completed.
3. Under **Ready to publish**, press **Publish**. The result and the pull request link appear under
   **Requests**.

Work leaves **Ready to publish** once it is on GitHub; a failed try stays. **Cancel** takes back a request the
publisher has not started.

A plan with several parts gives one branch per part. Nothing merges them yet.

## What it refuses

- Any branch other than `agent/<run>/<part>`, and any forced push.
- Work whose checks did not pass, or a run that is not completed or was removed.
- Work based on commits that are not on GitHub yet, because those would be published too.
- Any commit that touches `.github/`.
- A request that waited longer than 10 minutes.

## Limits

- Draft pull requests in a private repo need a paid GitHub plan. The branch is still pushed; clear the
  draft pull request box to publish only the branch.
- Checks run model-written code under your Windows account. Such code could in theory read what the
  publisher holds, so give the token access to one test repo only.
