"""Merges the verified commits of finished parts into a worktree (coordinator/combine.py).

Git does the merging. Where it cannot, the files keep git's conflict markers and the merge stays
open: the developer model rewrites those files and the commit that follows finishes the merge.
Every finished merge is kept on the work branch, so a retry goes on from there.
"""

from .gitops import GitError, git
from .paths import UnsafePath, inside

MARKS = ("<<<<<<< ", ">>>>>>> ")


class Conflict(Exception):
    def __init__(self, part: str, files: list[str]):
        self.part, self.files = part, files
        super().__init__(f"part {part} does not merge: both sides changed {', '.join(files[:10])}")


def _contains(path, sha: str) -> bool:
    try:
        git(path, "merge-base", "--is-ancestor", sha, "HEAD")
        return True
    except GitError:
        return False


def run(tree, merges) -> None:
    """Merge what is not in the branch yet. Raises Conflict and leaves that merge open."""
    with tree._lock:
        for merge in merges:
            if _contains(tree.path, merge.sha):
                continue
            try:
                git(tree.path, "merge", "--no-ff", "--no-edit", "-m", f"Combine {merge.part}", merge.sha)
            except GitError:
                files = [f for f in git(tree.path, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if f]
                if not files:
                    raise
                raise Conflict(merge.part, files) from None


def still_marked(root, files: list[str]) -> list[str]:
    """Conflicting files that still hold git's markers."""
    left = []
    for name in files:
        try:
            text = inside(root, name).read_text(encoding="utf-8", errors="replace")
        except (OSError, UnsafePath):
            continue  # Deleted, which can be the right answer.
        if any(line.startswith(MARKS) for line in text.splitlines()):
            left.append(name)
    return left


def finish(tree, part: str) -> None:
    """Commit the open merge, also if the result equals one side."""
    with tree._lock:
        git(tree.path, "add", "--all")
        git(tree.path, "commit", "--quiet", "--allow-empty", "-m", f"Combine {part}")
