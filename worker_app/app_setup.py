"""The Apps section of the panel: how the assistant may start a repo's app on this PC. Decided here, and only here."""

from pathlib import Path

from worker_node import apps
from worker_node.paths import repo_folders

MOST = 20


class AppSetup:
    def __init__(self, store, changed):
        self._store, self._changed = store, changed

    def _repos(self) -> list[str]:
        root = self._store.choices.repos_root
        try:
            return repo_folders(Path(root)) if root else []
        except OSError:
            return []

    def state(self) -> dict:
        return {"apps": [{"repo": repo, **app} for repo, app in self._store.choices.apps.items()], "repos": self._repos(), "browser": apps.browser().is_file()}

    def actions(self) -> dict:
        return {"/apps/add": self._add, "/apps/remove": self._remove}

    def _add(self, values: dict) -> None:
        repo, command, port = str(values.get("repo") or ""), str(values.get("command") or "").strip(), str(values.get("port") or "").strip()
        if repo not in self._repos():
            raise ValueError("Choose one of the repos of step 5.")
        if not command or len(command) > 300 or "\n" in command:
            raise ValueError("Write the command that starts the app, such as npm run dev.")
        if not port.isdigit() or not 1024 <= int(port) <= 65535:
            raise ValueError("Write the port at which the app answers, from 1024 to 65535.")
        apps.argv(command)  # Says so now if the program is not there.
        saved = {**self._store.choices.apps, repo: {"command": command, "port": int(port)}}
        if len(saved) > MOST:
            raise ValueError(f"At most {MOST} apps.")
        self._save(saved)

    def _remove(self, values: dict) -> None:
        self._save({r: a for r, a in self._store.choices.apps.items() if r != values.get("repo")})

    def _save(self, saved: dict) -> None:
        self._store.save(apps=saved)
        self._changed()
