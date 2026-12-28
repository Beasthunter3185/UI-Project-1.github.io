"""Starts a repo's app and looks at it, for the assistant's try_app (workspace.py).

How an app starts, and at which port, is written by the PC's owner in Agent Worker, step 9; nothing of it ever comes from
the coordinator or a model. The app runs in the copy with the changes, with the same bare environment as a check, and is ended
with everything it started. The browser is a program of its own (page_probe.py) in an environment of its own, and opens
nothing but that port on this PC. This still runs code a model wrote, with the owner's account: it is no wall.
"""

import asyncio
import json
import os
import re
import shlex
import shutil
import socket
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from . import proc
from .checks import clean, environment

START_SECONDS, LOOK_SECONDS = 60, 60
MAX_SHOT = 700_000  # Characters of base64.
_STEP = re.compile(r"(?:open /\S{0,300}|click .{1,120}|fill [^:\n]{1,80}: .{0,300}|press [A-Za-z0-9]{1,20})")


class App(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, max_length=300)
    port: int = Field(ge=1024, le=65535)


class CannotTry(ValueError):
    """Told to the model as it is."""


def parse(text: str | None) -> dict[str, App]:
    """The setting: a JSON object {repo folder: {command, port}}."""
    return {name: App.model_validate(app) for name, app in json.loads(text or "{}").items()}


def argv(command: str) -> list[str]:
    """No shell. Programs such as npm are .cmd files on Windows, so the full name is looked up."""
    parts = [p.strip('"') for p in shlex.split(command, posix=False)] if os.name == "nt" else shlex.split(command)
    program = shutil.which(parts[0]) if parts else None
    if program is None:
        raise ValueError(f"The program {parts[0] if parts else ''} was not found on this PC.")
    return [program, *parts[1:]]


def browser() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    folder = (Path(base) if base else Path.home() / ".local" / "share") / "AgentBrowser" / "env"
    return folder / "Scripts" / "python.exe" if os.name == "nt" else folder / "bin" / "python"


def _answers(port: int) -> bool:
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):  # Some dev servers use only the second.
        try:
            with socket.socket(family) as s:
                s.settimeout(0.3)
                if s.connect_ex((address, port)) == 0:
                    return True
        except OSError:
            continue
    return False


class _Modules:
    """Lets the copy use the node_modules of the owner's folder, which git does not carry over: a link one folder above the
    copy, where node looks too. Only the link is ever removed, never what it points to."""

    def __init__(self, tree):
        self._from, self._link = tree.main / "node_modules", tree.path.parent / "node_modules"

    def __enter__(self):
        self.__exit__()
        if self._from.is_dir():
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(self._from), str(self._link))
            else:
                self._link.symlink_to(self._from, target_is_directory=True)

    def __exit__(self, *_):
        if self._link.is_symlink() or getattr(self._link, "is_junction", lambda: False)():
            os.rmdir(self._link) if os.name == "nt" else os.unlink(self._link)


async def _probe(home: Path, port: int, steps: list[str], phone: bool) -> dict:
    from .config import ENV_NAMES
    ask, answer = home / "ask.json", home / "answer.json"
    ask.write_text(json.dumps({"address": f"http://localhost:{port}", "steps": steps, "phone": phone}), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ENV_NAMES.values()}  # No token near a page.
    done = await proc.run([str(browser()), "-I", str(Path(__file__).with_name("page_probe.py")), str(ask), str(answer)], home, env, LOOK_SECONDS)
    try:
        return json.loads(answer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CannotTry("the browser did not finish: " + (clean(done.output)[-300:] or f"stopped after {LOOK_SECONDS} s")) from None


def report(found: dict, log: str) -> str:
    out = [f"Page: {found['title'] or 'without a title'} at {found['at']}"]
    out += [f"Step {i}: {text}" for i, text in enumerate(found["steps"], 1)]
    out += ["Errors in the page:", *found["errors"][:15]] if found["errors"] else ["No errors in the page."]
    if found["blocked"]:
        out.append(f"Not loaded, because only the app itself may be opened: {', '.join(found['blocked'][:5])}")
    out += ["What can be used on the page:", *found["controls"][:40]] if found["controls"] else []
    out += ["Text on the page:", found["text"][:4000] or "(none)"]
    return "\n".join(out) + (f"\nLast output of the app:\n{log[-1500:]}" if log.strip() else "")


async def look(app: App, tree, steps: list[str], phone: bool) -> tuple[str, str]:
    """(what was found, screenshot as base64)."""
    if not browser().is_file():
        raise CannotTry("the browser part is not set up on this PC; docs/assistant.md says how")
    for step in steps:
        if not _STEP.fullmatch(step):
            raise CannotTry(f"the step {step[:80]!r} is not known. Write: open /path, click <text>, fill <label>: <text>, press Enter")
    if _answers(app.port):
        raise CannotTry(f"something already answers at port {app.port} on this PC, so it would not be this app. Its owner has to close it")
    output = bytearray()
    with tempfile.TemporaryDirectory(prefix="agent-app-", ignore_cleanup_errors=True) as folder, _Modules(tree):
        home = Path(folder)
        (home / "app").mkdir()
        running = asyncio.create_task(proc.run(argv(app.command), tree.path, environment(home / "app") | {"BROWSER": "none"},
                                               START_SECONDS + LOOK_SECONDS + 10, output))
        try:
            for _ in range(START_SECONDS * 4):
                if running.done() or await asyncio.to_thread(_answers, app.port):
                    break
                await asyncio.sleep(0.25)
            log = clean(output.decode("utf-8", errors="replace"))
            if running.done():
                raise CannotTry(f"the app ended at once. Its last output:\n{log[-2500:]}")
            if not await asyncio.to_thread(_answers, app.port):
                raise CannotTry(f"the app did not answer at port {app.port} within {START_SECONDS} s. Its last output:\n{log[-2500:]}")
            found = await _probe(home, app.port, steps, phone)
            shot = found["shot"] if len(found["shot"]) <= MAX_SHOT else ""
            return report(found, clean(output.decode("utf-8", errors="replace"))), shot
        finally:
            running.cancel()  # Kills everything it started.
            await asyncio.wait([running])
