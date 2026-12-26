"""Tools this PC's owner installed (worker_app/tool_setup.py), used through MCP.

A developer model may ask one between two looks at the repo (lookups.py). Three locks, all needed:
the owner installed it here and ticked its functions, the operator switched it on for the repo, and
the run was approved with it. Only functions their maker marks as read-only can be ticked. What a
model reads about a function is the text the owner saw, never what the tool says today.
"""

import json
import logging
import re
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from coordinator import runtime_keys

from . import tool_client
from .tool_models import ToolServer

log = logging.getLogger(__name__)
MAX_ASK = 2_000  # Characters.
_CALL = re.compile(r"([a-z0-9-]+)\.([\w.-]+)\s*(\{.*\})?", re.S)
# /org/project as in "library ID: /pallets/flask", but not the end of a web address.
_LIBRARY = re.compile(r"(?<![\w/:.])/[\w.-]+/[\w.-]+(?:/[\w.-]+)?")
_FILE = TypeAdapter(list[ToolServer])


def load(path: Path | None) -> list[ToolServer]:
    """The installed tools; none if the file is missing or damaged."""
    if path is None or not path.is_file():
        return []
    try:
        return _FILE.validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        log.warning("the list of tools cannot be read (%s), so none are used", type(exc).__name__)
        return []


def save(path: Path, servers: list[ToolServer]) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_bytes(_FILE.dump_json(servers, indent=2))
    temp.replace(path)


# --- what a model may ask ---
class ToolBox:
    """The tools of one task: installed here and switched on for its repo."""

    def __init__(self, servers: list[ToolServer], keys: dict[str, str], enabled: list[str]):
        self.keys, self.servers = keys, {s.id: s for s in servers if s.id in enabled and s.functions}

    def __bool__(self) -> bool:
        return bool(self.servers)

    @property
    def _docs(self) -> ToolServer | None:
        return next((s for s in self.servers.values() if s.recipe == "docs"), None)

    def offer(self) -> str:
        """Added to what lookups.OFFER says."""
        if not self.servers:
            return ""
        out = "\n\nThese tools are switched on too. Ask them in the same way, with lines like these:"
        if self._docs:
            out += ("\n=== DOCS: library name | what you want to know ==="
                    "\n  The current documentation of a public library. Use it when you are not sure that a "
                    "function exists or how it is called.")
        for server in self.servers.values():
            for f in server.functions if server.recipe is None else []:
                example = json.dumps({a: "..." for a in f.required or list(f.arguments)[:1]})
                extra = [f"{a} ({k})" for a, k in f.arguments.items()]
                out += f"\n=== TOOL: {server.id}.{f.name} {example} ===\n  {f.description[:200] or server.name}"
                out += f" Arguments: {', '.join(extra)}." if extra else ""
        return out + ("\nSuch a line leaves this PC. Ask in general words: never put code, file contents, "
                      "names of people or keys in it.")

    def from_calls(self, calls) -> list[tuple[str, str]]:
        """A call some models make instead of writing the line (see lookups.from_calls)."""
        found = []
        for name, given in calls:
            texts = {k.lower(): v for k, v in given.items() if isinstance(v, str)}
            asked = next((texts[k] for k in ("query", "question", "topic") if k in texts), "")
            library = next((texts[k] for k in ("library", "libraryname", "library_name", "libraryid") if k in texts), "")
            if self._docs and library and re.search(r"doc|librar", name, re.I):
                found.append(("DOCS", f"{library} | {asked or library}"))
                continue
            for server in self.servers.values():
                hit = next((f for f in server.functions if server.recipe is None and
                            re.split(r"[./:]|__", name)[-1] == f.name), None)
                if hit:
                    found.append(("TOOL", f"{server.id}.{hit.name} {json.dumps(given)}"))
        return found

    async def ask(self, kind: str, what: str) -> str:
        if len(what) > MAX_ASK:
            return f"Not sent: ask in at most {MAX_ASK} characters."
        if runtime_keys.redact(what) != what:
            return "Not sent: this looks like it holds a key or password."
        return await (self._ask_docs(what) if kind == "DOCS" else self._ask_tool(what))

    async def _ask_docs(self, what: str) -> str:
        server = self._docs
        if server is None:
            return "There is no such tool."
        library, _, question = (part.strip()[:300] for part in what.partition("|"))
        key, question = self.keys.get(server.id), question or library
        found = await tool_client.call(server, key, "resolve-library-id", {"libraryName": library, "query": question})
        named = re.search(r"library ID:?\W*(/[\w.-]+/[\w.-]+(?:/[\w.-]+)?)", found, re.I)
        library_id = named.group(1) if named else (m.group(0) if (m := _LIBRARY.search(found)) else None)
        if library_id is None:  # Also when the tool could not be reached: its message says so.
            return found[:500]
        answer = await tool_client.call(server, key, "query-docs", {"libraryId": library_id, "query": question})
        return f"Documentation of {library_id}:\n{answer}"

    async def _ask_tool(self, what: str) -> str:
        form = _CALL.fullmatch(what.strip())
        server = self.servers.get(form.group(1)) if form else None
        function = next((f for f in server.functions if f.name == form.group(2)), None) \
            if server and server.recipe is None else None
        if function is None:
            return "There is no such tool. Use only the ones listed above, written in the same way."
        try:
            given = json.loads(form.group(3) or "{}")
        except ValueError:
            return 'Not sent: the arguments must be JSON, such as {"query": "..."}.'
        wrong = [a for a in given if a not in function.arguments]
        missing = [a for a in function.required if a not in given]
        if wrong or missing:
            return (f"Not sent: it takes {', '.join(function.arguments) or 'no arguments'}"
                    + (f"; missing: {', '.join(missing)}" if missing else "") + ".")
        return await tool_client.call(server, self.keys.get(server.id), function.name, given)
