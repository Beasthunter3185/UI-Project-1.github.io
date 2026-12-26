"""How much text fits in Ollama's context window. Pure: no network, no files.

Ollama reads only `num_ctx` tokens of a request. Unless told otherwise it uses a small default
(4,096 tokens on graphics cards under 24 GB), and when a prompt is longer it drops the START of
it, which is where our task text and answer format are. So the worker always asks for a window
(OLLAMA_NUM_CTX, default below) and sizes what it sends to fit.

Token counts here are estimates: no tokenizer is installed. Code and English run at about 3.5
to 4 characters per token, so counting 3 errs on the side of sending less.
"""

import math

# 16k fits comfortably on a 16 GB card with an 8B model at 4-bit, and leaves room on a 20 GB
# card. A bigger window uses more graphics memory and must be chosen per PC.
DEFAULT_NUM_CTX = 16_384
MIN_NUM_CTX = 2_048
MAX_NUM_CTX = 262_144
CHARS_PER_TOKEN = 3
# Room left for the answer. Repo answers return whole files, so they can be long.
MIN_ANSWER_TOKENS = 2_048


def estimate_tokens(text: str) -> int:
    """A generous guess at how many tokens `text` is."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def answer_room(num_ctx: int) -> int:
    """Tokens kept free for the model's answer: a quarter of the window, at least 2,048."""
    return max(MIN_ANSWER_TOKENS, num_ctx // 4)


def prompt_room(num_ctx: int) -> int:
    """Tokens a prompt may use and still leave room for the answer."""
    return max(0, num_ctx - answer_room(num_ctx))


def chars_left(num_ctx: int | None, used: str, cap: int) -> int:
    """Characters of extra material (such as file contents) that still fit after `used`.

    None means the window is not managed here (OLLAMA_NUM_CTX=0): the old fixed cap applies.
    """
    if not num_ctx:
        return cap
    free = prompt_room(num_ctx) - estimate_tokens(used)
    return max(0, min(cap, free * CHARS_PER_TOKEN))


def overflow(num_ctx: int | None, prompt: str) -> str | None:
    """A plain-language warning if `prompt` will probably not fit, else None."""
    if not num_ctx:
        return None
    needed = estimate_tokens(prompt)
    if needed <= prompt_room(num_ctx):
        return None
    return (f"the prompt is about {needed:,} tokens but only {prompt_room(num_ctx):,} fit "
            f"(OLLAMA_NUM_CTX={num_ctx:,}, with {answer_room(num_ctx):,} kept for the answer); "
            "Ollama will drop the start of it, where the task is")
