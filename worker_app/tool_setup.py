"""The Tools section of the panel: the owner installs tools here, and only here.

A new tool is asked what it can do before it is stored. Only functions that its maker marks as
read-only can be ticked. The list is a file in the owner's folder; the keys are kept apart from it,
encrypted for this Windows account, and never shown again.
"""

import asyncio
import re

from pydantic import ValidationError

from worker_node import tool_client, tools
from worker_node.tool_models import DOCS, Function, ToolServer


def _command(line: str) -> list[str]:
    """Split like a command line; "quotes" keep a path with spaces together. Backslashes stay."""
    return [quoted or plain for quoted, plain in re.findall(r'"([^"]+)"|([^\s"]+)', line)]


def _reason(exc: BaseException) -> str:
    """The first real cause. Never its text: that may repeat a header or an argument."""
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    if isinstance(exc, ImportError):
        return "This version of the app was built without tool support."
    if isinstance(exc, FileNotFoundError):
        return "This program is not installed on the PC, or its path is wrong."
    if isinstance(exc, TimeoutError):
        return "It did not answer in time."
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return "It refused the key, or it needs one."
    return f"It could not be reached ({type(exc).__name__})."


class ToolSetup:
    def __init__(self, store, changed):
        """changed() restarts the worker, which reads the list only when it starts."""
        self._store, self._file, self._changed = store, store.tools_file, changed
        self._found = None  # (tool, key, [(function, read-only)]) between the two steps.

    def actions(self) -> dict:
        return {"/tools/docs": self._docs, "/tools/look": self._look, "/tools/add": self._add,
                "/tools/remove": self._remove}

    def state(self) -> list[dict]:
        keys = self._store.tool_keys()
        return [{**t.public(), "key": t.id in keys} for t in tools.load(self._file)]

    def _ask(self, server: ToolServer, key: str) -> list[tuple[Function, bool]]:
        try:
            return asyncio.run(tool_client.functions(server, key or None))
        except Exception as exc:
            raise ValueError(_reason(exc)) from None

    def _keep(self, server: ToolServer, key: str) -> None:
        others = [t for t in tools.load(self._file) if t.id != server.id]
        keys = {k: v for k, v in self._store.tool_keys().items() if k != server.id}
        self._store.save_tool_keys(keys | ({server.id: key} if key else {}))
        tools.save(self._file, [*others, server])
        self._changed()

    def _docs(self, values: dict) -> None:
        key = str(values.get("key") or "").strip()
        offered = {f.name for f, _ in self._ask(DOCS, key)}
        if not {f.name for f in DOCS.functions} <= offered:
            raise ValueError("The documentation service changed, and this version of the app does not fit it.")
        self._keep(DOCS, key)

    def _look(self, values: dict) -> dict:
        name, target = (str(values.get(k) or "").strip() for k in ("name", "target"))
        key, key_name = (str(values.get(k) or "").strip() for k in ("key", "key_name"))
        tool_id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-")
        if not tool_id or not target:
            raise ValueError("A tool needs a name, and an address or a program.")
        if any(t.id == tool_id for t in tools.load(self._file)) or tool_id == DOCS.id:
            raise ValueError("There is already a tool with this name.")
        web = "://" in target
        if key and not web and not key_name:
            raise ValueError("A program gets its key as an environment variable. Its instructions tell the name.")
        try:
            server = ToolServer(id=tool_id, name=name, url=target if web else None,
                                command=[] if web else _command(target), **({"key_name": key_name} if key_name else {}))
        except ValidationError as exc:
            raise ValueError(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None
        found = self._ask(server, key)
        self._found = (server, key, found)
        return {"functions": [{"name": f.name, "description": f.description, "read_only": ro} for f, ro in found]}

    def _add(self, values: dict) -> None:
        if self._found is None:
            raise ValueError("Look at the tool first.")
        server, key, found = self._found
        ticked = values.get("functions")
        chosen = [f for f, read_only in found if read_only and isinstance(ticked, list) and f.name in ticked]
        if not 1 <= len(chosen) <= 12:
            raise ValueError("Tick 1 to 12 functions.")
        self._keep(server.model_copy(update={"functions": chosen}), key)
        self._found = None

    def _remove(self, values: dict) -> None:
        gone = values.get("id")
        tools.save(self._file, [t for t in tools.load(self._file) if t.id != gone])
        self._store.save_tool_keys({k: v for k, v in self._store.tool_keys().items() if k != gone})
        self._changed()
