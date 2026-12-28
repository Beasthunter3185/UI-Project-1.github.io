"""One device connected to the relay: what it may ask for, and what it hears.

The device can only ask for an answer that stands in a chat to be read, or start live mode (live_talk.py). It never
sends text to speak, and nothing said or played here presses a card or allows anything.
"""

import asyncio
import json
import logging
from contextlib import aclosing

from . import assistant_chats, speech_text
from .auth import speaks_for
from .errors import NotFound
from .live_talk import Live
from .voice_relay import Relay, StationError

log = logging.getLogger(__name__)
MOST_SOUND = 16_000  # Bytes in one message of the microphone; 0.1 s are 3,200.
EARS_SECONDS = 15    # How long another PC is looked for when the one that listened is gone.
SEND_SECONDS = 10  # A device that takes nothing for this long is gone.


class Talk:
    def __init__(self, app, socket, relay: Relay):
        self.app, self.socket, self.relay = app, socket, relay
        self._work: asyncio.Task | None = None
        self.live: Live | None = None
        self._ear, self._ears = None, None  # The task that listens, and (station, number) that gets the sound.
        self._voice = None  # What the device was last told about the voice.

    async def tell(self, **message) -> None:
        await asyncio.wait_for(self.socket.send_text(json.dumps(message)), SEND_SECONDS)

    def tx(self, action):
        def go():
            with self.app.state.db.transaction() as conn:
                return action(conn)
        return asyncio.to_thread(go)

    async def _allowed(self, station) -> bool:
        return await self.tx(lambda conn: speaks_for(conn, self.app.state.settings, station.token, station.node_id))

    # --- speaking ---
    async def speak(self, sentences: list[str]) -> None:
        for sentence in sentences:
            await self.tell(say=sentence)
            async for station, piece in self.relay.say(sentence, self._allowed):
                about = station.about
                now = {"name": about.voice, "node_id": station.node_id, "rate": about.rate, "pitch": about.pitch, "effect": about.effect}
                if now != self._voice:
                    self._voice = now
                    await self.tell(voice=now)
                await asyncio.wait_for(self.socket.send_bytes(piece), SEND_SECONDS)

    async def _read(self, chat_id: str, message_id: int) -> None:
        try:
            chat = await self.tx(lambda conn: assistant_chats.detail(conn, chat_id))
            found = next((m for m in chat.messages if m.message_id == message_id and m.role == "assistant" and m.status == "done"), None)
            if found is None:
                raise NotFound("this answer is not there any more")
            await self.speak(speech_text.sentences(found.content))
            await self.tell(done="read")
        except (StationError, NotFound) as exc:
            await self.tell(error=str(exc))

    # --- hearing ---
    async def _listen(self) -> None:
        """Passes on what the ears notice. If their PC is lost, another one takes over, else the talk says so."""
        loop = asyncio.get_running_loop()
        end, reason = loop.time() + EARS_SECONDS, "No PC can listen now. Switch it on in Agent Worker, step 7."
        while loop.time() < end:
            for station in self.relay.parts("ears"):
                if not await self._allowed(station):
                    await self.relay.drop(station.node_id)
                    continue
                await self.tell(ears=station.node_id)
                try:
                    async with aclosing(station.hear(lambda number, at=station: setattr(self, "_ears", (at, number)))) as noticed:
                        async for item in noticed:
                            if isinstance(item, dict):
                                await self.live.noticed(item)
                except StationError as exc:
                    reason, end = str(exc), loop.time() + EARS_SECONDS
                finally:
                    self._ears = None
                await self.tell(ears=None)
            await asyncio.sleep(0.5)
        await self.tell(deaf=reason)

    async def _deafen(self) -> None:
        ear, live, self._ear, self._ears, self.live = self._ear, self.live, None, None, None
        if live:
            await live.close()
        if ear and not ear.done():
            ear.cancel()
            await asyncio.wait([ear])

    async def sound(self, data: bytes) -> None:
        if self._ears and not self.live.deaf() and 0 < len(data) <= MOST_SOUND:
            station, number = self._ears
            try:
                await station.feed(number, data)
            except Exception:
                station.gone = True  # _listen hears of it as its connection ends.

    # --- what the device asks ---
    async def stop(self) -> None:
        work, self._work = self._work, None
        if work and not work.done():
            work.cancel()
            await asyncio.wait([work])

    async def handle(self, message: dict) -> None:
        if isinstance(asked := message.get("read"), dict):
            await self.stop()
            self._work = asyncio.create_task(self.guard(self._read(str(asked.get("chat_id")), int(asked.get("message_id") or 0))))
        elif isinstance(asked := message.get("live"), dict):
            await self.stop()
            await self._deafen()
            chat = asked.get("chat_id")
            self.live = Live(self, chat if isinstance(chat, str) else None, asked.get("interrupt") is not False)
            self._ear = asyncio.create_task(self.guard(self._listen()))
            paused = asked.get("paused")
            await self.live.start(paused[:20] if isinstance(paused, str) else None)
        elif self.live:
            if message.get("stop"):
                await self.live.hush()
            elif isinstance(message.get("pause"), str):
                await self.live.pause(message["pause"][:20])
            elif message.get("resume"):
                await self.live.resume()
            elif isinstance(message.get("interrupt"), bool):
                self.live.interrupt = message["interrupt"]
            elif message.get("played"):
                self.live.played()
        elif message.get("stop"):
            await self.stop()
            await self.tell(done="stopped")

    async def guard(self, work) -> None:
        """Ends the connection if the device stopped taking anything, or if something here broke."""
        try:
            await work
        except Exception as exc:
            log.info("a talk ended (%s)", type(exc).__name__)
            await self.end("")

    async def end(self, reason: str) -> None:
        try:
            if reason:
                await self.tell(end=reason)
            await asyncio.wait_for(self.socket.close(), 5)
        except Exception:
            pass  # Already closed.

    async def run(self) -> None:
        old, self.relay.talk = self.relay.talk, self
        if old is not None:
            await old.end("Another device took over.")
        try:
            while True:
                got = await self.socket.receive()
                if got["type"] != "websocket.receive":
                    return
                if got.get("bytes") is not None:
                    await self.sound(got["bytes"])
                    continue
                try:
                    message = json.loads(got.get("text") or "null")
                    if isinstance(message, dict):
                        await self.handle(message)
                except (ValueError, TypeError):
                    continue
        finally:
            await self.stop()
            await self._deafen()
            if self.relay.talk is self:
                self.relay.talk = None
