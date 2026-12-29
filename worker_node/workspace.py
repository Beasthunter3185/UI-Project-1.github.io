"""Changes files for the assistant in a copy of a repo, and brings them into the owner's folder when they press Keep
(coordinator/workspaces.py).

The copy is a branch. Each step checks it out in a folder of its own, changes one thing, commits and removes that folder,
as repo runs do. Only keep() touches the owner's folder, with an ordinary merge that git refuses if it would overwrite
something of theirs.
"""

import asyncio
import re

from coordinator.gate_models import CheckSpec, RepoAssignment, StopHookPolicy
from coordinator.requests import DeskJob, DeskState, FileChange

from . import apps, projects
from .checks import run_check
from .edits import EditRejected, Edits, apply
from .gitops import GitError, commit_of, git
from .jobs import Job
from .paths import UnsafePath, inside, repo_folders
from .planning_looks import SECRET
from .worktrees import Worktree

KINDS = {"write", "change", "delete", "rename", "check", "try", "keep", "drop"}
MAX_DIFF, MAX_FILES = 100_000, 200


class Refused(ValueError):
    """Told to the model or the owner as it is."""


def _path(path: str) -> str:
    path = path.replace("\\", "/").strip().removeprefix("./")
    if SECRET.search(path):
        raise Refused(f"{path} usually holds secrets, so the assistant may not touch it")
    if path.lower().startswith(".github/"):
        raise Refused("files under .github decide what GitHub runs, so the assistant may not change them")
    return path


def _change(tree: Worktree, job: DeskJob) -> str:
    """Do one change in the checked-out copy. Returns it in words."""
    path = _path(job.path)
    target = inside(tree.path, path)
    if job.kind == "write":
        if target.exists() and path in tree.tracked(tree.base_sha):
            raise Refused(f"{path} exists already. Use change_file for a part of it, or delete_file first to write it anew")
        apply(tree.path, Edits(write={path: job.text}), [], {path}, True)
        return f"{path}, {len(job.text.splitlines())} lines"
    if not target.is_file() or path not in tree.tracked():
        raise Refused(f"there is no file {path}; list_folder shows what there is")
    if job.kind == "delete":
        apply(tree.path, Edits(delete=[path]), [], {path}, True)
        return path
    if job.kind == "rename":
        to = _path(job.to)
        new = inside(tree.path, to)
        if new.exists():
            raise Refused(f"{to} exists already")
        new.parent.mkdir(parents=True, exist_ok=True)
        target.rename(inside(tree.path, to))
        return f"{path} to {to}"
    try:
        text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path} is not a text file") from None
    old, open_end = job.old.replace("\r\n", "\n"), not text.endswith("\n")
    text += "\n" if open_end else ""  # Lines are compared whole, and the last one may have no end.
    count = text.count(old) if old else 0
    if count != 1:
        raise Refused(f"the text to replace stands {count} times in {path}. Read the file and give the exact lines, with enough around them to be found once"
                      if count else f"the text to replace is not in {path}. Read the file and copy the lines exactly, with their spaces")
    text = text.replace(old, job.text.replace("\r\n", "\n"))
    apply(tree.path, Edits(write={path: text.removesuffix("\n") if open_end else text}), [], {path}, True)
    return path


def state(tree: Worktree, what: str = "", check=None) -> DeskState:
    head = tree.head()
    files = []
    status = dict(reversed(line.split("\t", 1)) for line in git(tree.path, "diff", "--name-status", "--no-renames", tree.base_sha, head).splitlines())
    for line in git(tree.path, "diff", "--numstat", "--no-renames", tree.base_sha, head).splitlines():
        added, removed, path = line.split("\t", 2)
        files.append(FileChange(path=path, added=int(added) if added.isdigit() else 0, removed=int(removed) if removed.isdigit() else 0,
                                added_file=status.get(path) == "A", removed_file=status.get(path) == "D"))
    diff = tree.diff(head)
    if len(diff) > MAX_DIFF:
        diff = diff[:MAX_DIFF] + "\n[the rest is not shown here]"
    return DeskState(base=tree.base_sha, head=head, files=files[:MAX_FILES], diff=diff, what=what, check=check)


def _summary(now: DeskState) -> str:
    names = ", ".join(f.path for f in now.files[:30]) or "nothing"
    return f"The copy now differs from the main branch in: {names}."


def _tree(settings, job: DeskJob) -> Worktree:
    return Worktree(settings.repos_root, RepoAssignment(
        root_path=job.repo, base_ref=job.ref, base_sha=job.base, work_branch=job.branch, worktree_path=job.branch.split("/")[1] + "/assistant",
        policy=StopHookPolicy(checks=[CheckSpec(name="pytest")])))


def _leave(tree: Worktree) -> None:
    tree.close()
    if tree.base_sha and commit_of(tree.main, f"refs/heads/{tree.branch}") == tree.base_sha:
        git(tree.main, "branch", "-D", tree.branch)  # Nothing was changed, so nothing is kept.


def _edit(tree: Worktree, job: DeskJob) -> tuple[str, DeskState]:
    tree.create()
    what = _change(tree, job)
    tree.commit(f"Assistant: {job.kind} {what}"[:200])
    now = state(tree, what)
    return f"Done: {job.kind} {what}. {_summary(now)}", now


async def _check(settings, tree: Worktree, job: DeskJob) -> tuple[str, DeskState]:
    if not settings.allow_checks:
        raise Refused("this PC may not run checks; its owner can allow that in Agent Worker, step 4")
    await asyncio.to_thread(tree.create)
    found = await run_check(CheckSpec(name=job.check), tree, await asyncio.to_thread(tree.head), settings.projects)
    await asyncio.to_thread(tree.restore)
    now = await asyncio.to_thread(state, tree, "", found)
    return f"{job.check}: {found.status}.\n{found.output[-3000:]}", now


async def _try(settings, tree: Worktree, job: DeskJob) -> tuple[str, DeskState]:
    app = apps.parse(settings.apps).get(job.repo)
    if app is None:
        raise Refused("this PC's owner has not allowed starting this app; that is done in Agent Worker, step 9")
    if projects.is_apart(settings.projects, job.repo):
        raise Refused("this repo's code runs only in the separate Linux box, and apps cannot be shown from there yet")
    await asyncio.to_thread(tree.create)
    text, shot = await apps.look(app, tree, job.steps, job.phone)
    await asyncio.to_thread(tree.restore)
    now = await asyncio.to_thread(state, tree, "; ".join(job.steps)[:300])
    return text, now.model_copy(update={"shot": shot})


def keep(settings, job: DeskJob) -> tuple[str, DeskState]:
    """Merge the copy into the folder the owner works in. Nothing changes there if anything speaks against it."""
    folder = _folder(settings, job)
    head = commit_of(folder, f"refs/heads/{job.branch}")
    if head is None or head != job.head:
        raise Refused("the changes on this PC are not those you saw")
    on = git(folder, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if on != job.ref:
        raise Refused(f"the folder {job.repo} is on the branch {on} now, not on {job.ref}. Switch it to {job.ref} and press Keep again")
    if commit_of(folder, "MERGE_HEAD"):
        raise Refused(f"the folder {job.repo} is in the middle of a merge of yours. Finish that first")
    try:  # A trial that writes no files.
        git(folder, "merge-tree", "--write-tree", "--name-only", "HEAD", head)
    except GitError:
        raise Refused(f"{job.ref} has changed in the same places in the meantime, so the changes do not fit together. "
                      "Ask the assistant to start again from the newest state") from None
    title = re.sub(r"\s+", " ", job.title).strip() or "changes"
    try:
        git(folder, "merge", "--no-ff", "--no-edit", "--quiet", "-m", f"Assistant: {title}", head)
    except GitError as exc:
        raise Refused(f"something of yours in {job.repo} is in the way, so nothing was changed. Commit or put aside your own changes first. git says: "
                      f"{str(exc)[-250:]}") from None
    now = commit_of(folder, "HEAD")
    git(folder, "branch", "-D", job.branch)
    return f"Merged into {job.ref} in {job.repo}.", DeskState(base=job.base, head=now, done=True)


def drop(settings, job: DeskJob) -> tuple[str, DeskState]:
    folder = _folder(settings, job)
    if commit_of(folder, f"refs/heads/{job.branch}"):
        git(folder, "branch", "-D", job.branch)
    return "Thrown away.", DeskState(base=job.base, head=job.head, done=True)


def _folder(settings, job: DeskJob):
    if job.repo not in repo_folders(settings.repos_root) or not job.branch or not re.fullmatch(r"wip/[0-9a-f]{16}/assistant", job.branch):
        raise Refused("this repo is not on this PC any more")
    return inside(settings.repos_root, job.repo)


async def do(settings, job: DeskJob) -> tuple[str, DeskState | None]:
    try:
        if job.kind in ("keep", "drop"):
            return await asyncio.to_thread(keep if job.kind == "keep" else drop, settings, job)
        _folder(settings, job)
        tree = _tree(settings, job)
        try:
            if job.kind in ("check", "try"):
                return await (_check if job.kind == "check" else _try)(settings, tree, job)
            return await asyncio.to_thread(_edit, tree, job)
        finally:
            await asyncio.to_thread(_leave, tree)
    except (Refused, EditRejected, UnsafePath, apps.CannotTry) as exc:
        return f"Not done: {exc}.", None


async def run(executor, job: Job, wanted: DeskJob) -> None:
    results, now = await do(executor.settings, wanted)
    executor.jobs.check(job)
    await executor.client.desk(job.task_id, job.lease_id, results, now)
