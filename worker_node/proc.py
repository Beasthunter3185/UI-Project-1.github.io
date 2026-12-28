"""Runs one command with a time limit and makes sure nothing it started outlives it."""

import asyncio
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

KEEP_BYTES = 64 * 1024  # Only the end of the output is kept; that is where failures are.
WINDOWS = sys.platform == "win32"


@dataclass
class Finished:
    exit_code: int | None  # None: it was stopped at the time limit.
    seconds: float
    output: str


class _Job:
    """A Windows job object: closing it kills every process in it, including orphans."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w

        class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", w.DWORD),
                        ("sizes", ctypes.c_size_t * 2), ("active", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", w.DWORD * 2),
                        ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.restype = self.api.OpenProcess.restype = w.HANDLE
        self.api.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
        self.api.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.api.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        self.api.CloseHandle.argtypes = [w.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits),
                                                ctypes.sizeof(limits)):
            raise OSError("could not set up a job object")

    def add(self, pid: int) -> None:
        process = self.api.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
        added = process and self.api.AssignProcessToJobObject(self.handle, process)
        if process:
            self.api.CloseHandle(process)
        if not added:
            raise OSError("could not put the process in its job object")

    def close(self) -> None:
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


# The child waits for a line on stdin before it starts the real command, so it cannot start
# anything before it is in the job object.
_GATE = ("import subprocess,sys; sys.stdin.readline(); "
         "sys.exit(subprocess.run(sys.argv[1:], stdin=subprocess.DEVNULL).returncode)")


async def run(argv: list[str], cwd: Path, env: dict[str, str], timeout: float,
              tail: bytearray | None = None) -> Finished:
    """Never uses a shell. Cancelling this also kills the whole process tree. tail: gets the end of the output while it runs."""
    job = _Job() if WINDOWS else None
    started, process = time.monotonic(), None
    tail = bytearray() if tail is None else tail

    async def read() -> None:
        while chunk := await process.stdout.read(8192):
            tail.extend(chunk)
            del tail[:-KEEP_BYTES]

    def kill() -> None:
        if job:
            job.close()
        elif process:
            try:
                os.killpg(process.pid, signal.SIGKILL)  # Its own session, so its own group.
            except ProcessLookupError:
                pass

    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-c", _GATE, *argv, cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS
               else {"start_new_session": True}))
        if job:
            job.add(process.pid)
        reader = asyncio.create_task(read())
        process.stdin.write(b"\n")
        process.stdin.close()
        code = None
        try:
            async with asyncio.timeout(timeout):
                # Not wait(): that also waits for the output pipe, which a background process
                # left behind by the command would hold open.
                while process.returncode is None:
                    await asyncio.sleep(0.05)
                code = process.returncode
        except TimeoutError:
            pass
        kill()  # Also ends background processes, which would hold the output pipe open.
        await asyncio.wait([reader], timeout=5)
        reader.cancel()
    finally:
        kill()
        if process and process.returncode is None:
            await asyncio.shield(process.wait())
    text = bytes(tail).decode("utf-8", errors="replace").replace("\r\n", "\n")
    return Finished(code, time.monotonic() - started, text)
