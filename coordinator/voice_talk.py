"""One device connected to the relay: what it may ask for, and what it hears.

The device can only ask for an answer that stands in a chat to be read. It never sends text to speak,
and nothing said or played here presses a card or allows anything.
"""

import asyncio
import json
import logging

from . import assistant_chats, speech_text
from .auth import speaks_for
from .errors import NotFound
from .voice_relay import Relay, StationError

log = logging.getLogger(__name__)
SEND_SECONDS = 10  # A device that takes nothing for this long is gone.


class Talk:
    def __init__(self, app, socket, relay: Relay):
        self.app, self.socket, self.relay = app, socket, relay
        self._work: asyncio.Task | None = None
        self._voice = None  # What the device was last told about the voice.

    async def tell(self, **message) -> None:
        await asyncio.wait_for(self.socket.send_text(json.dumps(message)), SEND_SECONDS)

    def _tx(self, action):
        def go():
            with self.app.state.db.transaction() as conn:
                return action(conn)
        return asyncio.to_thread(go)

    async def _allowed(self, station) -> bool:
        return await self._tx(lambda conn: speaks_for(conn, self.app.state.settings, station.token, station.node_id))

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
            chat = await self._tx(lambda conn: assistant_chats.detail(conn, chat_id))
            found = next((m for m in chat.messages if m.message_id == message_id and m.role == "assistant" and m.status == "done"), None)
            if found is None:
                raise NotFound("this answer is not there any more")
            await self.speak(speech_text.sentences(found.content))
            await self.tell(done="read")
        except (StationError, NotFound) as exc:
            await self.tell(error=str(exc))

    # --- what the device asks ---
    async def stop(self) -> None:
        work, self._work = self._work, None
        if work and not work.done():
            work.cancel()
            await asyncio.wait([work])

    async def handle(self, message: dict) -> None:
        if isinstance(asked := message.get("read"), dict):
            await self.stop()
            self._work = asyncio.create_task(self._guard(self._read(str(asked.get("chat_id")), int(asked.get("message_id") or 0))))
        elif message.get("stop"):
            await self.stop()
            await self.tell(done="stopped")

    async def _guard(self, work) -> None:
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
                try:
                    message = json.loads(got.get("text") or "null")
                    if isinstance(message, dict):
                        await self.handle(message)
                except (ValueError, TypeError):
                    continue
        finally:
            await self.stop()
            if self.relay.talk is self:
                self.relay.talk = None
