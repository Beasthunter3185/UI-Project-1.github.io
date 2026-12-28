"""Passes sound between one listener's device and the PCs that speak and hear (docs/live-mode.md).

In memory only: no sound and no sentence is stored or logged. PCs connect outward, one connection per
part ("mouth" speaks, "ears" hear). A device needs a ticket that works once; see routes/voice.py.
Everything here runs on the event loop, so it needs no locks.
"""

import asyncio
import json
import secrets
import time
from contextlib import aclosing

from pydantic import BaseModel, ConfigDict, Field

TICKET_SECONDS, MAX_TICKETS = 30, 20
MAX_WAITING = 200     # Pieces of sound for a device that is too slow: about 40 seconds. Then it is given up.
ANSWER_SECONDS = 20   # Without a sound or a word from the PC for this long, another PC is tried.
MAX_PIECE = 16_000    # Bytes; 0.2 s at 24 kHz are 9,600.


class Hello(BaseModel):
    """The first message of a PC's part."""

    model_config = ConfigDict(extra="ignore")

    part: str = Field(pattern=r"^(mouth|ears)$")
    model: str = Field(max_length=60)
    rank: int = Field(default=0, ge=0, le=9)  # The highest one is used.
    voice: str = Field(default="", max_length=60)
    rate: int = Field(default=24000, ge=8000, le=48000)
    pitch: float = Field(default=1.0, ge=0.5, le=2.0)
    effect: str = Field(default="none", pattern=r"^(none|radio|robot)$")


class StationError(RuntimeError):
    """The PC could not do it. The message is safe to show."""


class Station:
    """One part of one PC, for as long as it is connected."""

    def __init__(self, socket, node_id: str, token: str, hello: Hello):
        self.socket, self.node_id, self.token, self.about = socket, node_id, token, hello
        self._jobs: dict[int, asyncio.Queue] = {}
        self._next, self.gone = 0, False

    def public(self) -> dict:
        return {"node_id": self.node_id, "model": self.about.model, "voice": self.about.voice}

    async def send(self, message: dict) -> None:
        await asyncio.wait_for(self.socket.send_text(json.dumps(message)), 10)

    async def listen(self) -> None:
        """Hands what the PC sends to whoever waits for it, until it disconnects."""
        try:
            while True:
                got = await self.socket.receive()
                if got["type"] != "websocket.receive":
                    return
                if (data := got.get("bytes")) is not None:
                    if 4 < len(data) <= MAX_PIECE + 4:
                        self._give(int.from_bytes(data[:4], "big"), data[4:])
                    continue
                try:
                    message = json.loads(got.get("text") or "")
                    number = int(message["id"])
                except (ValueError, KeyError, TypeError):
                    continue
                self._give(number, message)
        finally:
            self.gone = True
            for number in list(self._jobs):
                self._give(number, {"failed": f"{self.node_id} disconnected"})

    def _give(self, number: int, item) -> None:
        queue = self._jobs.get(number)
        if queue is not None:
            queue.put_nowait(item if queue.qsize() < MAX_WAITING else {"failed": "the device is too slow for the sound"})

    def open(self) -> tuple[int, asyncio.Queue]:
        self._next = (self._next + 1) % 2**32
        self._jobs[self._next] = queue = asyncio.Queue()
        return self._next, queue

    async def close(self, number: int) -> None:
        self._jobs.pop(number, None)
        if not self.gone:
            try:
                await self.send({"stop": number})
            except Exception:
                self.gone = True  # listen() notices as well; nothing is waiting for this answer.

    async def feed(self, number: int, sound: bytes) -> None:
        await asyncio.wait_for(self.socket.send_bytes(number.to_bytes(4, "big") + sound), 10)

    async def hear(self, opened):
        """What the ears notice: {"speech": bool} and {"heard": words}. opened(number): sound goes to feed() with it."""
        number, queue = self.open()
        try:
            await self.send({"listen": number})
            opened(number)
            while True:
                item = await queue.get()  # Silence is normal here, so no time limit; a lost PC ends it (listen()).
                if isinstance(item, dict) and "failed" in item:
                    raise StationError(str(item["failed"])[:200])
                yield item
        except StationError:
            raise
        except Exception as exc:
            raise StationError(f"{self.node_id} disconnected") from exc
        finally:
            await self.close(number)

    async def say(self, text: str):
        """Yields the sound of one sentence. Leaving early stops the PC too."""
        number, queue = self.open()
        finished = False
        try:
            await self.send({"say": text, "id": number})
            while True:
                item = await asyncio.wait_for(queue.get(), ANSWER_SECONDS)
                if isinstance(item, bytes):
                    yield item
                elif item.get("done"):
                    finished = True
                    return
                elif "failed" in item:
                    raise StationError(str(item["failed"])[:200])
        except TimeoutError:
            raise StationError(f"{self.node_id} did not answer in time") from None
        except StationError:
            raise
        except Exception as exc:  # The socket was closed while sending.
            raise StationError(f"{self.node_id} disconnected") from exc
        finally:
            if finished:
                self._jobs.pop(number, None)
            else:
                await self.close(number)


class Relay:
    def __init__(self):
        self.stations: dict[tuple[str, str], Station] = {}
        self._tickets: dict[str, float] = {}
        self.talk = None  # The one device that listens or speaks now (voice_talk.py).

    # --- tickets ---
    def ticket(self) -> str:
        now = time.monotonic()
        self._tickets = {k: t for k, t in self._tickets.items() if t > now}
        while len(self._tickets) >= MAX_TICKETS:
            self._tickets.pop(next(iter(self._tickets)))
        key = secrets.token_urlsafe(32)
        self._tickets[key] = now + TICKET_SECONDS
        return key

    def redeem(self, key: object) -> bool:
        return isinstance(key, str) and self._tickets.pop(key, 0) > time.monotonic()

    # --- the PCs ---
    async def join(self, station: Station) -> None:
        """Serves one PC's part until it disconnects. A newer connection replaces an older one."""
        key = (station.node_id, station.about.part)
        old, self.stations[key] = self.stations.get(key), station
        if old is not None:
            await _close(old.socket)
        try:
            await station.listen()
        finally:
            if self.stations.get(key) is station:
                del self.stations[key]

    def parts(self, part: str) -> list[Station]:
        return sorted((s for s in self.stations.values() if s.about.part == part and not s.gone),
                      key=lambda s: (-s.about.rank, s.node_id))

    async def drop(self, node_id: str) -> None:
        """This PC was shut out: end what it still has open."""
        for station in [s for s in self.stations.values() if s.node_id == node_id]:
            station.gone = True
            await _close(station.socket)

    async def say(self, text: str, allowed):
        """(station, piece of sound) of one sentence, from the best PC that can. allowed(station): still trusted?"""
        reason = "no PC can speak now"
        for station in self.parts("mouth"):
            if not await allowed(station):
                await self.drop(station.node_id)
                continue
            started = False
            try:
                async with aclosing(station.say(text)) as pieces:
                    async for piece in pieces:
                        started = True
                        yield station, piece
                return
            except StationError as exc:
                reason = str(exc)
                if started:  # Half a sentence was heard; saying it again in another voice is worse.
                    return
        raise StationError(reason)


async def _close(socket) -> None:
    try:
        await asyncio.wait_for(socket.close(), 5)
    except Exception:
        pass  # It was gone already.
