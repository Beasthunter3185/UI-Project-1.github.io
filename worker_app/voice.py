"""Runs a voice program (the mouth or the ears) and carries its messages to the coordinator.

The program runs in the voice's own Python environment and never sees the PC's token or an address: it only gets one
sentence at a time through a pipe. This PC connects outward; nothing connects to it.
"""

import asyncio
import json
import logging
import subprocess
import threading
from pathlib import Path

from . import pipes

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_SECONDS = 1800  # The first start may download a model of several GB.
log = logging.getLogger(__name__)


class Refused(RuntimeError):
    """The coordinator does not accept this PC's token."""


class VoicePart:
    """command(): the program to run, or None while this part is switched off. address(): (wss address, token)."""

    def __init__(self, part: str, command, address, folder: Path, wait: float = 5.0):
        self.part, self._command, self._address, self._folder, self._wait = part, command, address, folder, wait
        self.text, self.ready, self._link = "", False, None
        self._last, self._loop, self._task = "", asyncio.new_event_loop(), None
        threading.Thread(target=self._loop.run_forever, daemon=True).start()

    def update(self) -> None:
        """After a change of the settings: stop, and start again if it is switched on."""
        asyncio.run_coroutine_threadsafe(self._restart(), self._loop).result(60)

    def close(self) -> None:
        if not self._loop.is_running():
            return
        asyncio.run_coroutine_threadsafe(self._stop(), self._loop).result(60)
        self._loop.call_soon_threadsafe(self._loop.stop)

    async def _stop(self) -> None:
        task, self._task, self.ready, self.text = self._task, None, False, ""
        if task:
            task.cancel()
            await asyncio.wait([task])

    async def _restart(self) -> None:
        await self._stop()
        command = self._command()
        if command and self._address():
            self._task = asyncio.create_task(self._keep(command))

    async def _keep(self, command: list[str]) -> None:
        delay = self._wait
        while True:
            try:
                await self._run(command)
                self.text = "It ended by itself."
            except Refused as exc:
                self.text, self.ready = str(exc), False
                return  # Trying again would not help. Connecting this PC anew calls update().
            except Exception as exc:
                self.text = f"{self._last or type(exc).__name__}. Trying again."[-400:]
                log.warning("%s: %s", self.part, type(exc).__name__)
            self.ready = False
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    async def _run(self, command: list[str]) -> None:
        self.text, self._last = "Loading the voice model. The first time it is downloaded.", ""
        child = await asyncio.create_subprocess_exec(
            *command, cwd=self._folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=NO_WINDOW, limit=pipes.MAX * 2)
        errors = asyncio.create_task(self._errors(child))
        try:
            hello = await asyncio.wait_for(self._next(child), START_SECONDS)
            if not isinstance(hello, dict) or "model" not in hello:
                raise RuntimeError("unexpected start")
            await self._connected(child, {**hello, "part": self.part})
        finally:
            child.stdin.close()  # The program ends when its input does.
            try:
                await asyncio.wait_for(child.wait(), 10)
            except TimeoutError:
                child.kill()
            await asyncio.wait([errors], timeout=2)  # Its last words say what was wrong.
            errors.cancel()

    async def _errors(self, child) -> None:
        """The last line the program wrote, to say what is wrong. It never holds what is spoken."""
        while line := await child.stderr.readline():
            if text := line.decode("utf-8", errors="replace").strip():
                self._last = text.split("\r")[-1][-300:]

    @staticmethod
    async def _next(child) -> dict | bytes:
        kind, size = pipes.split(await child.stdout.readexactly(pipes.HEAD_SIZE))
        data = await child.stdout.readexactly(size)
        return data if kind == b"B" else json.loads(data)

    async def _forward(self, child) -> None:
        """One reader for the program's whole life: a frame must never be left half read when a connection ends."""
        while True:
            try:
                content = await self._next(child)
            except Exception:  # The program is gone, so the coordinator must hear that too.
                if self._link:
                    await self._link.close()
                raise
            if link := self._link:
                try:
                    await link.send(content if isinstance(content, bytes) else json.dumps(content))
                except Exception as exc:  # The connection's own loop notices this too.
                    log.debug("not sent: %s", type(exc).__name__)

    async def _connected(self, child, hello: dict) -> None:
        """Keeps the loaded program while the connection comes and goes."""
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus, WebSocketException
        delay, reading = 1.0, asyncio.create_task(self._forward(child))
        try:
            while not reading.done():
                url, token = self._address()
                try:
                    async with connect(url, additional_headers={"Authorization": f"Bearer {token}"}, proxy=None,
                                       max_size=64 * 1024, open_timeout=10, logger=logging.getLogger("worker_app.quiet")) as link:
                        await link.send(json.dumps(hello))
                        self._link, self.text, self.ready, delay = link, "", True, 1.0
                        async for message in link:
                            child.stdin.write(pipes.frame(message if isinstance(message, bytes) else json.loads(message)))
                            await child.stdin.drain()
                except InvalidStatus as exc:
                    if exc.response.status_code in (401, 403):
                        raise Refused("The coordinator does not accept this PC, or it has no voice yet. Update the coordinator, "
                                      "or connect this PC again in step 3.") from None
                except (OSError, TimeoutError, WebSocketException):
                    pass
                self._link, self.ready, self.text = None, False, "No connection to the coordinator. Trying again."
                if not reading.done():
                    child.stdin.write(pipes.frame({"stop": "all"}))
                await asyncio.wait([reading], timeout=delay)
                delay = min(delay * 2, 60)
            reading.result()  # Raises what ended it: the program is gone.
        finally:
            self._link = None
            reading.cancel()
