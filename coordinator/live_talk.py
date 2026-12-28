"""Live mode: hears a sentence, puts it into a chat as if typed, and has the answer spoken (docs/live-mode.md).

The device only gives sound, plays sound and shows the state it is told, so the browser and the phone app behave the
same. What was said has no more power than typed words: it never presses a card and never allows anything.
"""

import asyncio
import re
import time

from . import assistant, assistant_chats, speech_text
from .errors import LeaseError, NotFound
from .providers import ProviderConflict
from .voice_relay import StationError

QUIET_SECONDS, LONG_SECONDS = 60, 30 * 60
MOMENT_SECONDS = 2.0     # Longer thinking than this gets a short sign that he heard you.
PLAYING_SECONDS = 180    # The device says when it is silent again; without a word from it, this long is enough.
PHRASES = {"moment": "One moment.", "goodbye": "Goodbye.", "failed": "I have no answer. The reason is on the screen.",
           "card": "This needs your hand. It is on the screen.", "still": "We have been talking for half an hour. Tap, if you wish to go on."}
_BYE = re.compile(r"(good ?bye|bye( bye)?|stop listening|end live mode|that('s| is) all|auf wiedersehen|tsch[uü]ss|h[oö]r auf zuzuh[oö]ren)"
                  r"(,? (now|then|for now|thank you|thanks|danke))?")


def bye(text: str) -> bool:
    """Only when it is all that was said: "why did it say goodbye?" is a question."""
    said = re.sub(r"[^\w' ]+", "", text.lower()).strip()
    return _BYE.fullmatch(re.sub(r"^(ok|okay|thank you|thanks|danke|well) ", "", said)) is not None


class Live:
    def __init__(self, talk, chat_id: str | None, interrupt: bool):
        self.talk, self.chat_id, self.interrupt = talk, chat_id, interrupt
        self.state, self._more, self._talking = "starting", "", False
        self._task: asyncio.Task | None = None
        self._clock: asyncio.Task | None = None
        self._silent = asyncio.Event()  # The device played everything it got.
        self._last = self._began = time.monotonic()

    async def _set(self, state: str, **more) -> None:
        self.state, self._last = state, time.monotonic()
        await self.talk.tell(state=state, **more)

    async def start(self, paused: str | None = None) -> None:
        """paused: it was before the connection was lost, so the microphone must not come on by itself."""
        self._clock = asyncio.create_task(self.talk.guard(self._watch()))
        if paused:
            await self._set("paused", why=paused)
        else:
            await self._set("listening")

    async def close(self) -> None:
        for task in (self._task, self._clock):
            if task and not task.done():
                task.cancel()
                await asyncio.wait([task])

    def deaf(self) -> bool:
        """Is the microphone's sound left out now?"""
        return self.state in ("paused", "over") or (self.state == "speaking" and not self.interrupt)

    # --- what the ears notice ---
    async def noticed(self, item: dict) -> None:
        if self.deaf():
            return
        if "speech" in item:
            self._talking, self._last = item["speech"], time.monotonic()
            await self.talk.tell(speech=self._talking)
            if self._talking and self.state == "speaking":
                await self.hush()
        if text := item.get("heard"):
            await self.talk.tell(you=text)
            if bye(text):
                await self._begin(self._farewell())
            elif self._task and not self._task.done():
                self._more = f"{self._more} {text}".strip()  # Goes on with it once the answer is there.
            else:
                await self._begin(self._think(text))

    async def _begin(self, work) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.wait([self._task])
        self._task = asyncio.create_task(self.talk.guard(work))

    async def hush(self) -> None:
        """You talk, or tapped: he stops."""
        if self.state == "speaking":
            if self._task and not self._task.done():
                self._task.cancel()
                await asyncio.wait([self._task])
            await self.talk.tell(hush=True)
            await self._set("listening")

    async def pause(self, why: str) -> None:
        if self.state in ("paused", "over"):
            return
        await self.hush()
        self._talking = False
        await self._set("paused", why=why)

    async def resume(self) -> None:
        if self.state == "paused":
            self._began = time.monotonic()
            await self._set("thinking" if self._task and not self._task.done() else "listening")

    async def _unpaused(self) -> None:
        """An answer waits until you go on: a pause must never end by itself, because the microphone goes on with it."""
        while self.state == "paused":
            await asyncio.sleep(0.2)

    def played(self) -> None:
        self._silent.set()

    # --- one question ---
    async def _say(self, *names: str) -> None:
        await self._aloud([PHRASES[n] for n in names])

    async def _aloud(self, sentences: list[str]) -> None:
        self._silent.clear()
        try:
            await self.talk.speak(sentences)
        except StationError as exc:  # The words are on the screen anyway.
            await self.talk.tell(error=str(exc))
        await self.talk.tell(done="read")

    async def _all_heard(self) -> None:
        try:
            await asyncio.wait_for(self._silent.wait(), PLAYING_SECONDS)
        except TimeoutError:
            pass

    async def _farewell(self) -> None:
        await self._set("speaking")
        await self._say("goodbye")
        await self._all_heard()
        await self._set("over", why="goodbye")

    def _ask(self, conn, text: str) -> int:
        assistant.require_model(conn)
        self.chat_id = assistant_chats.say(conn, self.chat_id, text, spoken=True)
        return assistant_chats.pending(conn, self.chat_id)["message_id"]

    def _found(self, conn, message_id: int):
        return next((m for m in assistant_chats.detail(conn, self.chat_id).messages if m.message_id == message_id), None)

    async def _think(self, text: str) -> None:
        await self._set("thinking")
        while True:
            self._more = ""
            try:
                asked = text[:4000]
                message_id = await self.talk.tx(lambda conn: self._ask(conn, asked))
                await self.talk.tell(chat_id=self.chat_id)
                message = await self._answer(message_id)
            except (ProviderConflict, LeaseError, NotFound) as exc:
                await self._unpaused()
                await self.talk.tell(error=str(exc))
                await self._set("speaking")
                await self._say("failed")
                await self._all_heard()
                return await self._set("listening")
            while self._talking:  # You are adding something; wait for it.
                await asyncio.sleep(0.2)
            await self._unpaused()
            if not self._more:
                break
            text = self._more
        failed, card = message.status != "done", message.card is not None and not message.card.off
        await self._set("speaking")
        await self.talk.tell(answer={"message_id": message_id, "text": message.content or message.reason, "failed": failed, "card": card})
        spoken = [PHRASES["failed"]] if failed else speech_text.sentences(message.content)
        await self._aloud(spoken + ([PHRASES["card"]] if card else []))
        await self._all_heard()
        await self._set("card" if card else "listening")

    async def _answer(self, message_id: int):
        began, moment, asked = time.monotonic(), False, False
        while True:
            message = await self.talk.tx(lambda conn: self._found(conn, message_id))
            if message is None:
                raise NotFound("this chat was removed")
            if message.status != "pending":
                return message
            if message.permission != asked and self.state != "paused":  # The window is on the screen. Words never answer it.
                asked = message.permission
                await self._set("card" if asked else "thinking")
                if asked:
                    await self._say("card")
            if not moment and not asked and time.monotonic() - began > MOMENT_SECONDS and not self._talking and self.state != "paused":
                moment = True
                await self._say("moment")
            await self.talk.tell(waiting=message.waiting)
            await asyncio.sleep(0.4)

    # --- time ---
    async def _watch(self) -> None:
        while self.state != "over":
            await asyncio.sleep(0.5)
            now = time.monotonic()
            if self.state in ("listening", "card") and not self._talking:
                if now - self._began > LONG_SECONDS:
                    await self._say("still")
                    await self.pause("long")
                elif now - self._last > QUIET_SECONDS:
                    await self.pause("quiet")
