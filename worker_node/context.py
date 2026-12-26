"""How much text fits in the model's context (WORKER_CONTEXT_TOKENS). Pure: no network, no files.

Ollama refuses a prompt that does not fit (runner.py). This sizes the optional part of a repo
prompt, the file contents, so that a big file does not make the whole task too long.

Token counts here are estimates: no tokenizer is installed. Code and English run at about 3.5
to 4 characters per token, so counting 3 errs on the side of sending less.
"""

import math

SUGGESTED = 16_384  # Suits an 8B model at 4-bit on a 16 GB card. More needs more graphics memory.
MIN_CONTEXT = 2_048  # The smallest WORKER_CONTEXT_TOKENS that config.py accepts.
CHARS_PER_TOKEN = 3
# Room left for the answer. Repo answers return whole files, so they can be long.
MIN_ANSWER_TOKENS = 2_048


def estimate_tokens(text: str) -> int:
    """A generous guess at how many tokens `text` is."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def answer_room(context_tokens: int) -> int:
    """Tokens kept free for the model's answer: a quarter of the window, at least 2,048."""
    return max(MIN_ANSWER_TOKENS, context_tokens // 4)


def prompt_room(context_tokens: int) -> int:
    """Tokens a prompt may use and still leave room for the answer."""
    return max(0, context_tokens - answer_room(context_tokens))


def chars_left(context_tokens: int | None, used: str, cap: int) -> int:
    """Characters of extra material (such as file contents) that still fit after `used`.

    None: WORKER_CONTEXT_TOKENS is not set, so the size is unknown and only the cap applies.
    """
    if not context_tokens:
        return cap
    free = prompt_room(context_tokens) - estimate_tokens(used)
    return max(0, min(cap, free * CHARS_PER_TOKEN))
