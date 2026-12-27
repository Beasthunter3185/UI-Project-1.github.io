"""Fits a planning prompt into a fixed number of characters.

The rules, the draft and the request are never cut: a model that sees half a plan would quietly
drop the other half. Only the oldest part of the chat may go, and the model is told so.
"""

import time

from .models import NODE_ONLINE_TTL_SECONDS

CLOUD_LIMIT, CLOUD_CHAT = 120_000, 24_000  # Characters: the whole prompt, and chat within it.
# Ollama silently drops the start of a prompt that is longer than its context, so this covers
# everything that is sent, not only the chat.
LOCAL_LIMIT = 8_000
LOCAL_MOST = 60_000
MIN_CHAT = 1_000  # With less room than this for the newest messages, a reply is guesswork.
CUT = "[earlier messages left out]\n"


class PromptTooLarge(ValueError):
    """The plan leaves no room for the conversation. The message is safe to show."""


def local_limit(conn) -> int:
    """More than LOCAL_LIMIT only if every PC that could write this says how large its context is
    (WORKER_CONTEXT_TOKENS). A quarter stays free for the answer, at 2.5 characters per token."""
    sizes = [r[0] for r in conn.execute(
        "SELECT json_extract(n.hardware, '$.context_tokens') FROM nodes n JOIN node_roles r USING (node_id) WHERE "
        "n.compute_enabled = 1 AND n.last_seen > ? AND r.role = 'planner' AND r.approved = 1",
        (time.time() - NODE_ONLINE_TTL_SECONDS,))]
    if not sizes or not all(isinstance(s, int) for s in sizes):
        return LOCAL_LIMIT
    return max(LOCAL_LIMIT, min(LOCAL_MOST, min(sizes) * 3 // 4 * 5 // 2))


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
