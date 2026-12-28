"""Does what the assistant asked this PC for (coordinator/desk.py): list, read or search. Read-only.

A repo is read at its branch's newest commit, so the owner's own checkout is never touched.
"""

import asyncio

from coordinator.models import DeskJob

from .desk_trees import FolderTree
from .jobs import Job
from .paths import UnsafePath
from .planning_looks import open_tree

MAX_TEXT, MAX_NAMES = 16_000, 200


def _clean(path: str) -> str:
    path = path.replace("\\", "/").strip().removeprefix("./").strip("/")
    return "" if path == "." else path


def listing(files: list[str], path: str) -> str:
    """One level: folders with how many files are in them, then files."""
    start = _clean(path)
    start = start and start + "/"
    folders, own = {}, []
    for file in files:
        if file.startswith(start):
            first, _, rest = file[len(start):].partition("/")
            if rest:
                folders[first] = folders.get(first, 0) + 1
            else:
                own.append(first)
    lines = [f"{name}/ ({count} file{'s' if count > 1 else ''})" for name, count in sorted(folders.items())] + sorted(own)
    if not lines:
        return "This is a file; read_file shows it." if start[:-1] in files else "There is no such folder, or it is empty."
    more = f"\n[and {len(lines) - MAX_NAMES} more]" if len(lines) > MAX_NAMES else ""
    return "\n".join(lines[:MAX_NAMES]) + more


def reading(tree, path: str, from_line: int) -> str:
    files, path = tree.tracked(), _clean(path)
    if path not in files:
        name = path.lower().rsplit("/", 1)[-1]
        near = [f for f in files if f.lower().rsplit("/", 1)[-1] == name][:5]
        return "There is no such file." + (f" Did you mean: {', '.join(near)}" if near else "")
    text = tree.text(path)
    if text is None:
        return "This is not a text file, or it is too large."
    lines = text.splitlines()
    if from_line > max(1, len(lines)):
        return f"The file has only {len(lines)} lines."
    out, used, at = [], 0, from_line - 1
    while at < len(lines) and used + len(lines[at]) < MAX_TEXT:
        out.append(lines[at])
        used += len(lines[at]) + 1
        at += 1
    if at == from_line - 1 and at < len(lines):  # One endless line, as in a minified file.
        out, at = [lines[at][:MAX_TEXT] + " [line cut here]"], at + 1
    end = f"\n[more: go on with from_line {at + 1}]" if at < len(lines) else ""
    return f"{path}, lines {from_line} to {at} of {len(lines)}:\n" + "\n".join(out) + end


def do(settings, job: DeskJob) -> str:
    if job.repo:
        tree = open_tree(settings.repos_root, job.repo, job.ref)
    elif job.folder in (allowed := settings.folders_by_name()):
        tree = FolderTree(allowed[job.folder])
    else:
        raise UnsafePath("this folder is no longer allowed on the PC")
    if job.kind == "list":
        found = listing(tree.tracked(), job.path)
    elif job.kind == "read":
        found = reading(tree, job.path, job.from_line)
    else:
        found = tree.search(job.text)
    return found + ("\n[This folder has too many files; only a part of it was looked at.]" if getattr(tree, "cut", False) else "")


async def run(executor, job: Job, wanted: DeskJob) -> None:
    results = await asyncio.to_thread(do, executor.settings, wanted)
    executor.jobs.check(job)  # Nothing leaves this PC without a live lease.
    await executor.client.desk(job.task_id, job.lease_id, results)
