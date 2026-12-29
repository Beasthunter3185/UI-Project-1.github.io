"""The Projects section of the panel: a repo's own install and test commands. Written, installed and tried here, and only here."""

import asyncio
import re
import subprocess
from pathlib import Path

from pydantic import ValidationError

from worker_node import box
from worker_node.checks import CheckUnavailable
from worker_node.gitops import commit_of
from worker_node.paths import repo_folders
from worker_node.project_suggest import some_test, suggest
from worker_node.projects import Place, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MOST = 20
SYSTEM = "Ubuntu-24.04"
NO_WSL = ("WSL is not on this PC yet. Open PowerShell as administrator, run: wsl --install --no-distribution   "
          "Then restart Windows and press this button again.")


def _lines(value) -> list[str]:
    return [line.strip() for line in str(value or "").splitlines() if line.strip()]


def read_form(values: dict) -> Project:
    """The page's text fields as a Project, or a sentence that says what is wrong."""
    minutes, checks = str(values.get("minutes") or "10").strip(), {}
    if not minutes.isdigit():
        raise ValueError("Write the minutes as a number from 1 to 60.")
    for line in _lines(values.get("checks")):
        name, sign, command = (part.strip() for part in line.partition("="))
        if not sign or not command:
            raise ValueError(f"Write a check as name = command, not: {line[:80]}")
        if name.lstrip("*").strip() in checks:
            raise ValueError(f"The check {name} is there twice.")
        checks[name.lstrip("*").strip()] = {"command": command, "minutes": int(minutes), "tests": not name.startswith("*")}
    try:
        return Project(where=values.get("where"), install=_lines(values.get("install")), checks=checks, one=str(values.get("one") or "").strip() or None,
                       keep=[k for k in re.split(r"[,\s]+", str(values.get("keep") or "")) if k])
    except ValidationError as exc:
        first = exc.errors()[0]
        where = str(first["loc"][0]) if first["loc"] else ""
        raise ValueError({"checks": "Write one to four checks. A name has small letters, digits and -, at most 24. Minutes: 1 to 60.",
                          "install": "At most six install commands, each on one line.", "keep": "Folders to keep: plain names such as node_modules, at most ten.",
                          "where": "Choose where it runs.",
                          "one": "Write the command for one test file on one line, with {file} where the path goes."}.get(where, first["msg"])) from None


class ProjectSetup:
    def __init__(self, store, work, changed):
        self._store, self._work, self._changed, self._box = store, work, changed, None

    def _root(self) -> Path:
        return Path(self._store.choices.repos_root)

    def _repos(self) -> list[str]:
        try:
            return repo_folders(self._root()) if self._store.choices.repos_root else []
        except OSError:
            return []

    def state(self) -> dict:
        repos, shown = self._repos(), []
        for repo, saved in self._store.choices.projects.items():
            project = Project.model_validate(saved)
            place = Place(self._root(), repo, project)
            shown.append({"repo": repo, **project.model_dump(), "ready": place.ready, "tried": place.state().get("tried", {}), "there": repo in repos})
        return {"projects": shown, "repos": repos, "allowed": self._store.choices.allow_checks, "box": self._box or ("ready" if any(p["where"] == "apart" and p["ready"] for p in shown) else None)}

    def actions(self) -> dict:
        return {"/projects/look": self._look, "/projects/add": self._add, "/projects/install": self._install_again, "/projects/remove": self._remove,
                "/projects/box": lambda v: self._work._run(self._make_box), "/projects/box-look": self._look_at_box}

    def _repo(self, values: dict) -> str:
        repo = str(values.get("repo") or "")
        if repo not in self._repos():
            raise ValueError("Choose one of the repos of step 5.")
        return repo

    def _look(self, values: dict) -> dict:
        return {"found": suggest(self._root() / self._repo(values), values.get("where") != "here")}

    def _look_at_box(self, _values: dict) -> None:
        self._box = box.problem() or "ready"

    def _add(self, values: dict) -> None:
        repo, project = self._repo(values), read_form(values)
        saved = {**self._store.choices.projects, repo: project.model_dump()}
        if len(saved) > MOST:
            raise ValueError(f"At most {MOST} projects.")
        self._start(repo, project)
        self._store.save(projects=saved)

    def _install_again(self, values: dict) -> None:
        repo = self._repo(values)
        self._start(repo, parse_one(self._store.choices.projects, repo))

    def _start(self, repo: str, project: Project) -> None:
        if not self._store.choices.allow_checks:
            raise ValueError("First allow checks in step 5 and save. This runs the project's code.")
        if project.where == "apart":
            self._look_at_box({})
            if self._box != "ready":
                raise ValueError(f"The separate Linux box is needed first: {self._box}.")
        self._work._run(self._install, repo, project)

    def _install(self, repo: str, project: Project) -> str:
        """In the background: installs, then runs every check once on the newest commit."""
        place = Place(self._root(), repo, project)
        try:
            self._work.text = f"Installing {repo}. This can take some minutes."
            try:
                head, tried = asyncio.run(place.install()), {}
            except (CheckUnavailable, box.NoBox, ValueError) as exc:
                raise RuntimeError(str(exc)) from None
            for name in project.checks:
                self._work.text = f"Trying {repo}: {name}."
                found = asyncio.run(place.check(name, head))
                tried[name] = {"status": found.status, "seconds": round(found.duration_seconds), "output": found.output[-1500:]}
            if project.one and (file := some_test(place.main, head)):
                self._work.text = f"Trying {repo}: one test file."
                found = asyncio.run(place.check("one", head, only=file))
                tried["one test file"] = {"status": found.status, "seconds": round(found.duration_seconds), "output": f"{file}\n{found.output[-1500:]}"}
            place.save({**place.state(), "tried": tried, "commit": commit_of(place.main, head)})
        finally:
            self._changed()  # The worker tells the coordinator what this PC offers now.
        bad = [n for n, t in tried.items() if t["status"] != "passed"]
        return f"{repo} is installed. " + ("Not passed on its newest commit: " + ", ".join(bad) + ". See below." if bad else "All its checks pass on its newest commit.")

    def _remove(self, values: dict) -> None:
        repo = str(values.get("repo") or "")
        saved = dict(self._store.choices.projects)
        if repo not in saved:
            return
        place = Place(self._root(), repo, Project.model_validate(saved.pop(repo)))
        self._store.save(projects=saved)
        try:
            place.clear()
        except (OSError, box.NoBox):
            pass  # Only takes room. The commands are gone, which is what counts.
        place.save({})
        self._changed()

    # --- the separate Linux box ---
    def _make_box(self) -> str:
        def wsl(*args: str, stdin: bytes | None = None, timeout: float = 1800) -> str:
            done = subprocess.run(["wsl.exe", *args], input=stdin or b"", capture_output=True, timeout=timeout, env=box._env(), creationflags=NO_WINDOW)
            said = (done.stdout + done.stderr).decode("utf-8", errors="replace").replace("\0", "").strip()
            if done.returncode:
                raise RuntimeError(said[-300:] or f"wsl.exe ended with code {done.returncode}")
            return said

        try:
            wsl("--version", timeout=60)
        except (OSError, RuntimeError):
            raise RuntimeError(NO_WSL) from None
        try:
            there = wsl("--list", "--quiet", timeout=60).split()
        except RuntimeError:  # So it answers when there is no system at all.
            there = []
        if box.NAME not in there:
            self._work.text = "Downloading Ubuntu for the separate Linux box."
            wsl("--install", "-d", SYSTEM, "--name", box.NAME, "--no-launch")
        self._work.text = "Setting up the separate Linux box: Node, Python, Java and git."
        script = Path(__file__).with_name("box_setup.sh").read_bytes().replace(b"\r\n", b"\n")
        wsl("-d", box.NAME, "-u", "root", "--cd", "/", "--exec", "/bin/bash", "-s", stdin=script)
        wsl("--terminate", box.NAME, timeout=60)  # Its settings count from the next start.
        self._look_at_box({})
        if self._box != "ready":
            raise RuntimeError(self._box)
        return "The separate Linux box is ready."


def parse_one(projects: dict, repo: str) -> Project:
    if repo not in projects:
        raise ValueError("This repo has no commands yet.")
    return Project.model_validate(projects[repo])
