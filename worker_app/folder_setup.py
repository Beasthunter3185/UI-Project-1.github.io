"""The Folders section of the panel: what the assistant may read on this PC. Decided here, and only here."""

import re
from pathlib import Path

from worker_node.desk_trees import FolderTree, check

from . import windows

MOST = 20


class FolderSetup:
    def __init__(self, store, changed):
        self._store, self._changed = store, changed

    def state(self) -> list[dict]:
        return [{"name": name, "path": path, "there": Path(path).is_dir()} for name, path in self._store.choices.folders.items()]

    def actions(self) -> dict:
        return {"/folders/pick": self._pick, "/folders/add": self._add, "/folders/remove": self._remove}

    def _pick(self, _values: dict) -> dict:
        """Only fills in the fields."""
        chosen = windows.choose_folder("")
        if not chosen:
            return {"folder": ""}
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(chosen).name).strip("-_")[:39]
        return {"folder": chosen, "name": name}

    def _add(self, values: dict) -> dict:
        name, path = str(values.get("name") or "").strip(), Path(str(values.get("folder") or "").strip())
        folders = dict(self._store.choices.folders)
        check(name, path)
        if any(n.lower() == name.lower() for n in folders):
            raise ValueError("There is already a folder with that name.")
        if len(folders) >= MOST:
            raise ValueError(f"At most {MOST} folders.")
        self._save({**folders, name: str(path.resolve())})
        tree = FolderTree(path)
        return {"added": name, "files": len(tree.tracked()), "cut": tree.cut}

    def _remove(self, values: dict) -> None:
        self._save({n: p for n, p in self._store.choices.folders.items() if n != values.get("name")})

    def _save(self, folders: dict) -> None:
        self._store.save(folders=folders)
        self._changed()
