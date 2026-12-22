"""Fits a planning prompt into a fixed number of characters. Pure.

The rules, the draft and the request are never cut: a model that sees half a plan would quietly
drop the other half. Only the oldest part of the chat may go, and the model is told so.
"""

CLOUD_LIMIT, CLOUD_CHAT = 120_000, 24_000  # Characters: the whole prompt, and chat within it.
# Ollama silently drops the start of a prompt that is longer than its context, so this covers
# everything that is sent, not only the chat.
LOCAL_LIMIT = 8_000
MIN_CHAT = 1_000  # With less room than this for the newest messages, a reply is guesswork.
CUT = "[earlier messages left out]\n"


class PromptTooLarge(ValueError):
    """The plan leaves no room for the conversation. The message is safe to show."""


def fit(before: str, chat: str, after: str, limit: int,
        chat_limit: int | None = None) -> tuple[str, int]:
    """before + chat + after within `limit`, and how many characters of old chat were cut."""
    room = limit - len(before) - len(after)
    if room < min(len(chat), MIN_CHAT):
        raise PromptTooLarge(f"the plan is too large for this model: {len(before) + len(after)} "
                             f"characters before any chat, and the limit is {limit}")
    room = min(room, chat_limit or room)
    dropped = 0
    if len(chat) > room:
        dropped = len(chat) - room + len(CUT)
        chat = CUT + chat[dropped:]
    return before + chat + after, dropped
