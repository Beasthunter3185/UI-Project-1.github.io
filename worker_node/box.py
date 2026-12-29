"""The separate Linux box for code of strangers: a WSL2 system of its own, named AgentBox.

box_setup.sh prepares it: a user without rights, no Windows drives, no way to start Windows programs. All this module does is
call one fixed script in it (/opt/agentbox/place) as that user; a command travels as a file, never as an argument. The box has
the internet and the home network, like any program on this PC.
"""

import asyncio
import io
import os
import shlex
import shutil
import subprocess
import tarfile
from pathlib import Path

from . import proc
from .project_files import File

NAME, USER, PLACE = "AgentBox", "agent", "/opt/agentbox/place"
VERSION = "1"  # Of box_setup.sh. A box made by another one is set up again.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class NoBox(RuntimeError):
    """There is no usable box on this PC."""


def _env() -> dict[str, str]:
    from .config import ENV_NAMES
    return {k: v for k, v in os.environ.items() if k not in ENV_NAMES.values() and k != "WSLENV"} | {"WSL_UTF8": "1"}


def call(*args: str, user: str = USER) -> list[str]:
    program = shutil.which("wsl.exe")
    if program is None:
        raise NoBox("WSL is not installed on this PC")
    return [program, "-d", NAME, "-u", user, "--cd", "/", "--exec", *args]


def _ask(*args: str, stdin: bytes = b"", timeout: float = 120) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(call(PLACE, *args), input=stdin, capture_output=True, env=_env(), timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NoBox(f"the separate Linux box did not answer ({type(exc).__name__})") from None
    if done.returncode:
        said = (done.stderr or done.stdout).decode("utf-8", errors="replace").replace("\0", "").strip()
        raise NoBox(f"the separate Linux box did not work: {said[-300:] or f'code {done.returncode}'}")
    return done


def problem() -> str:
    """"" if the box is there and really apart, else what is wrong. The box checks itself, as its user."""
    try:
        said = _ask("look", timeout=60).stdout.decode("utf-8", errors="replace").split()
    except NoBox as exc:
        return str(exc)
    if said[:1] != [VERSION]:
        return "the separate Linux box was made by another version; set it up again"
    return "" if len(said) == 1 else "the separate Linux box is not apart from Windows: " + ", ".join(said[1:])


def put(name: str, keep: list[str], files: list[File]) -> None:
    """The way in for every install and check, so whether the box is still apart is asked here."""
    if wrong := problem():
        raise NoBox(wrong)
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for file in files:
            info = tarfile.TarInfo(file.path)
            if file.kind == "link":
                info.type, info.linkname = tarfile.SYMTYPE, file.data.decode("utf-8", errors="replace")
                tar.addfile(info)
                continue
            info.size, info.mode = len(file.data), 0o755 if file.kind == "program" else 0o644
            tar.addfile(info, io.BytesIO(file.data))
    _ask("put", name, *keep, stdin=packed.getvalue(), timeout=300)


def drop(name: str) -> None:
    _ask("drop", name)


def script(commands: list[str]) -> bytes:
    """Each command as its own line without a shell's special meaning, up to the first that fails."""
    return "".join(shlex.join(shlex.split(c)) + " || exit $?\n" for c in commands).encode()


async def run(name: str, commands: list[str], seconds: float, tail: bytearray | None = None) -> proc.Finished:
    await asyncio.to_thread(_ask, "script", name, stdin=script(commands))
    try:
        # The box has the time limit too, a little later, in case ending wsl.exe does not end what runs inside.
        return await proc.run(call(PLACE, "run", name, str(int(seconds) + 15)), Path.home(), _env(), seconds, tail)
    finally:
        await asyncio.shield(asyncio.to_thread(_stop))


def _stop() -> None:
    """Ends everything the box's user still has running. It ends this call too, so its answer says nothing."""
    try:
        _ask("stop", timeout=30)
    except NoBox:
        pass
