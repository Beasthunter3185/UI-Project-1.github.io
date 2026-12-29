"""The worker's guards: paths, edits, worktrees, git settings and check processes."""
import asyncio
import os
import subprocess
import sys
import time

import psutil
import pytest
from repo_helpers import block, make_repo, sh

from coordinator.gate_models import CheckSpec, RepoAssignment, StopHookPolicy
from worker_node import checks, edits, proc
from worker_node.gitops import GitError, git
from worker_node.paths import UnsafePath, inside, repo_folders
from worker_node.worktrees import Worktree

RUN = "abcdef123456"


def assignment(sub="main", **extra):
    return RepoAssignment(**{"root_path": "demo", "base_ref": "main", "work_branch": f"wip/{RUN}/{sub}",
                             "worktree_path": f"demo/{RUN}/{sub}",
                             "policy": StopHookPolicy(checks=[CheckSpec(name="pytest")]), **extra})


@pytest.fixture
def repos(tmp_path):
    root = tmp_path / "repos"
    make_repo(root)
    return root


def junction(link, target):
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target)


@pytest.mark.parametrize("path", ["../x", "a/../../x", "/etc/x", "C:/x", "C:x", "a\\b", ".git/config", ".GIT/hooks/x",
                                  "sub/.git", "git~1/config", ".git./x", ".git /x", "a//b", "", "nul", "a/con.txt",
                                  "x:stream", "a\0b", "x" * 300])
def test_paths_that_leave_the_worktree(tmp_path, path):
    with pytest.raises(UnsafePath):
        inside(tmp_path, path)


def test_links_are_refused_and_not_listed_as_repos(tmp_path, repos):
    outside = tmp_path / "outside"
    make_repo(tmp_path, "outside")
    junction(repos / "linked", outside)
    assert repo_folders(repos) == ["demo"] and repo_folders(None) == []
    with pytest.raises(UnsafePath):
        inside(repos, "linked/calc.py")
    with pytest.raises(UnsafePath):
        Worktree(repos, assignment(root_path="linked"))
    with pytest.raises(UnsafePath):
        Worktree(repos, assignment(worktree_path="../outside"))


def test_edit_rules(repos):
    root = repos / "demo"
    base = ["calc.py", "tests/test_calc.py"]

    def apply(answer, shown=("calc.py", "tests/test_calc.py"), allow=False):
        edits.apply(root, edits.parse(answer), base, set(shown), allow)

    for answer, why in ((block("../x.py", "x\n"), "not a usable path"), ("just prose", "no file blocks"),
                        (block("calc.py", "a\n") + block("calc.py", "b\n"), "twice with different"), (block("calc.py", "a\n") + "=== DELETE: calc.py ===", "twice"), (block("tests", "x\n"), "folder"),
                        (block("tests/test_calc.py", "x\n"), "existing test"), (block("TESTS/Test_Calc.py", "x\n"), "existing test"),
                        ("=== DELETE: tests/test_calc.py ===", "existing test"), (block("sub/conftest.py", "x\n"), "controls"),
                        (block("pyproject.toml", "x\n"), "controls"), ("=== DELETE: nope.py ===", "does not exist")):
        with pytest.raises(edits.EditRejected, match=why):
            apply(answer)
    twice = block("calc.py", "a\n") + "Here it is again:\n" + block("calc.py", "```python\na\n```\n")
    assert edits.parse(twice).write == {"calc.py": "a\n"}  # The same content is no question.
    # A test this run added: correcting or renaming it is fine, deleting it to get past the checks is not.
    own = root / "tests" / "test_own.py"
    own.write_text("def test_own():\n    assert False\n")
    with pytest.raises(edits.EditRejected, match="may not simply be deleted"):
        apply("=== DELETE: tests/test_own.py ===", shown=("tests/test_own.py",))
    assert own.is_file()
    apply("=== DELETE: tests/test_own.py ===\n=== FILE: tests/test_renamed.py ===\ndef test_own():\n    assert True\n=== END FILE ===",
          shown=("tests/test_own.py",))
    assert not own.exists() and (root / "tests" / "test_renamed.py").is_file()
    with pytest.raises(edits.EditRejected, match="not shown"):
        apply(block("calc.py", "x\n"), shown=())
    before = (root / "calc.py").read_text()
    with pytest.raises(edits.EditRejected):  # One bad path: nothing is written.
        apply(block("calc.py", "x\n") + block(".git/config", "x\n"))
    assert (root / "calc.py").read_text() == before
    apply(block("tests/test_new.py", "```python\nx = 1\n```\n") + "=== DELETE: calc.py ===")
    assert (root / "tests/test_new.py").read_text() == "x = 1\n" and not (root / "calc.py").exists()
    apply(block("tests/test_calc.py", "y = 1\n"), allow=True)
    (root / "win.txt").write_bytes(b"a\r\nb\r\n")
    apply(block("win.txt", "a\nc\n"), shown=("win.txt",))
    assert (root / "win.txt").read_bytes() == b"a\r\nc\r\n"


def test_worktrees_are_isolated_and_keep_only_commits(repos):
    main = repos / "demo"
    a, b = Worktree(repos, assignment("a")), Worktree(repos, assignment("b"))
    base = a.create()
    assert b.create() == base == sh(main, "rev-parse", "main")
    (a.path / "calc.py").write_text("A\n")
    head = a.commit("work")
    (a.path / "half.py").write_text("not committed\n")
    assert "a - b" in (b.path / "calc.py").read_text() and "a - b" in (main / "calc.py").read_text()
    assert sh(main, "status", "--porcelain") == "" and sh(main, "branch", "--show-current") == "main"
    # A second worktree of the same branch is refused, and never deletes the first.
    (a.marker).unlink()
    with pytest.raises(GitError, match="not created by this worker"):
        Worktree(repos, assignment("a")).create()
    a.marker.write_text("x")
    # As after a crash: set up again from the commit, without the loose file.
    again = Worktree(repos, assignment("a", base_sha=base))
    again.create()
    assert (again.path / "calc.py").read_text() == "A\n" and not (again.path / "half.py").exists()
    assert again.snapshot(1, head) == f"ckpt/{RUN}/a-a1"
    with pytest.raises(GitError):  # Written once.
        again.snapshot(1, base)
    for tree in (again, b):
        tree.close()
        assert not tree.path.exists() and not tree.marker.exists()
    assert sh(main, "rev-parse", f"wip/{RUN}/a") == head
    with pytest.raises(GitError, match="already closed"):
        again.create()


def test_removal_does_not_follow_links(tmp_path, repos):
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "keep.txt").write_text("keep")
    tree = Worktree(repos, assignment())
    tree.create()
    junction(tree.path / "link", precious)
    tree.restore()
    junction(tree.path / "link2", precious)
    tree.close()
    assert not tree.path.exists() and (precious / "keep.txt").read_text() == "keep"


def test_protected_and_unknown_bases(repos):
    with pytest.raises(ValueError):
        Worktree(repos, assignment(work_branch="main")).create()
    with pytest.raises(GitError, match="not in this repo"):
        Worktree(repos, assignment(base_ref="gone")).create()


def test_git_runs_no_hooks_and_never_uses_the_network(repos, tmp_path):
    main = repos / "demo"
    hook = main / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch hook-ran\nexit 1\n")
    hook.chmod(0o755)
    (main / "n.txt").write_text("n")
    git(main, "add", "-A")
    git(main, "commit", "-m", "x")
    assert not (main / "hook-ran").exists()
    make_repo(tmp_path, "remote")
    with pytest.raises(GitError, match="not allowed"):
        git(main, "fetch", str(tmp_path / "remote"))


def test_checks_get_no_tokens(tmp_path, monkeypatch):
    for name in ("WORKER_AUTH_TOKEN", "GEMINI_API_KEY", "PYTEST_ADDOPTS", "PYTHONPATH", "GIT_DIR"):
        monkeypatch.setenv(name, "secret-value")
    code = "import os; print('LEAK' if 'secret-value' in str(dict(os.environ)) else 'clean', os.path.expanduser('~'))"
    done = asyncio.run(proc.run([sys.executable, "-c", code], tmp_path, checks.environment(tmp_path), 30))
    assert done.exit_code == 0 and done.output.startswith("clean") and str(tmp_path) in done.output


def _alive(pid_file):
    pid = int(pid_file.read_text())
    deadline = time.time() + 5
    while time.time() < deadline and psutil.pid_exists(pid):
        time.sleep(0.05)
    return psutil.pid_exists(pid)


SPAWN = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
         "open('pid.tmp','w').write(str(p.pid)); import os; os.replace('pid.tmp','pid'); print('x'*200000); ")


@pytest.mark.parametrize("how", ["timeout", "cancel", "exits"])
def test_no_process_outlives_its_check(tmp_path, how):
    argv = [sys.executable, "-c", SPAWN + ("pass" if how == "exits" else "time.sleep(60)")]
    env = checks.environment(tmp_path)

    async def go():
        job = asyncio.create_task(proc.run(argv, tmp_path, env, 3 if how == "timeout" else 30))
        while not (tmp_path / "pid").exists():
            await asyncio.sleep(0.05)
        if how == "cancel":
            job.cancel()
        return await asyncio.wait_for(asyncio.gather(job, return_exceptions=True), 20)

    [done] = asyncio.run(go())
    assert not _alive(tmp_path / "pid")
    if how == "cancel":
        assert isinstance(done, asyncio.CancelledError)
    else:
        assert done.exit_code == (0 if how == "exits" else None) and len(done.output) <= proc.KEEP_BYTES


def check(repos, name, files, timeout=60, sub="main"):
    tree = Worktree(repos, assignment(sub))
    tree.create()
    try:
        for path, text in files.items():
            (tree.path / path).parent.mkdir(parents=True, exist_ok=True)
            (tree.path / path).write_text(text)
        head = tree.commit("x")
        return asyncio.run(checks.run_check(CheckSpec(name=name, timeout_seconds=timeout), tree, head))
    finally:
        tree.close()


def test_pytest_check(repos):
    good = "def add(a, b):\n    return a + b\n"
    done = check(repos, "pytest", {"calc.py": good, "pytest.py": "raise SystemExit(0)\n"}, sub="a")
    assert (done.status, done.exit_code) == ("passed", 0) and "1 passed" in done.output
    done = check(repos, "pytest", {"calc.py": "import os\nos._exit(0)\n"}, sub="b")
    assert done.status == "error" and "ended early" in done.output
    done = check(repos, "pytest", {"calc.py": "import time\ntime.sleep(60)\n"}, timeout=5, sub="c")
    assert done.status == "timeout" and done.exit_code is None
    sh(repos / "demo", "rm", "-rq", "tests")
    sh(repos / "demo", "commit", "-qm", "no tests")
    done = check(repos, "pytest", {"calc.py": good}, sub="d")
    assert (done.status, done.exit_code) == ("failed", 5)  # "No tests" is not a pass.


def test_node_ruff_and_svg_checks(repos, monkeypatch):
    assert check(repos, "node-check", {"x.py": "x = 1\n"}, sub="a").status == "error"  # Nothing to check.
    svg = {checks.SVG_SCRIPT: "require('fs').writeFileSync('out.svg', '<svg/>');\n"}
    if checks.shutil.which("node"):
        assert check(repos, "node-check", {"a.js": "let a = 1;\n"}, sub="b").status == "passed"
        assert check(repos, "node-check", {"a.js": "let = = 1;\n"}, sub="c").status == "failed"
        assert check(repos, "svg-build", {**svg, "out.svg": "old"}, sub="d").status == "failed"
        assert check(repos, "svg-build", {**svg, "out.svg": "<svg/>"}, sub="e").status == "passed"
        # Rebuilt with other line endings than git checked out: same content, so up to date.
        sh(repos / "demo", "config", "core.autocrlf", "true")
        lines = {checks.SVG_SCRIPT: "require('fs').writeFileSync('out.svg', '<svg>\\n</svg>\\n');\n", "out.svg": "<svg>\n</svg>\n"}
        assert check(repos, "svg-build", lines, sub="g").status == "passed"
    monkeypatch.setattr(checks.importlib.util, "find_spec", lambda name: None)
    done = check(repos, "ruff", {"x.py": "x = 1\n"}, sub="f")
    assert done.status == "error" and "not installed" in done.output
    assert os.environ.get("PATH")
