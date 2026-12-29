"""Turns an answer into sentences to say aloud. Pure. Code, long lists and ids stay on the screen."""

import re

MAX_CHARS, MAX_SENTENCE, MIN_SENTENCE, PASSAGE, LIST_ITEMS = 1500, 280, 25, 140, 4
REST = "The rest is on the screen."
_CODE = re.compile(r"```.*?(```|\Z)", re.S)
_LINK = re.compile(r"\[([^\]\n]{1,200})\]\([^)\n]*\)")
_URL = re.compile(r"https?://\S+")
_ID = re.compile(r"\s*\(?\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,40}\b\)?")
_PATH = re.compile(r"(?<![\w/])(?:[\w.-]+/)+([\w.-]+)")
_ASIDE = re.compile(r"\s+\(([^()\n]{1,200})\)")  # Brackets make a voice act.
_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+")


def _lists(lines: list[str]) -> list[str]:
    """Keeps the first items of a long list and says how many more there are."""
    out, run = [], []

    def close():
        extra = len(run) - LIST_ITEMS
        out.extend(run if extra < 2 else [*run[:LIST_ITEMS], f"And {extra} more, on the screen."])
        run.clear()

    for line in lines:
        if _ITEM.match(line):
            text = _ITEM.sub("", line).strip()
            run.append(text if text[-1:] in ".!?:" else text + ".")
        elif line.strip():
            close()
            out.append(line.strip())
    close()
    return out


def _pieces(text: str) -> list[str]:
    """A sentence that is too long, cut where a speaker would breathe."""
    out = []
    while len(text) > MAX_SENTENCE:
        at = max(text.rfind(mark, 60, MAX_SENTENCE) for mark in (", ", "; ", ": "))
        at = at + 1 if at > 0 else text.rfind(" ", 1, MAX_SENTENCE)
        at = at if at > 0 else MAX_SENTENCE
        out.append(text[:at].strip())
        text = text[at:].strip()
    return [*out, text] if text else out


def sentences(text: str) -> list[str]:
    text = _CODE.sub("\nThe code is on the screen.\n", text)
    text = _URL.sub("a link", _LINK.sub(r"\1", text))
    text = _PATH.sub(r"\1", _ID.sub("", text))
    lines = _lists([re.sub(r"^\s*(#{1,6}|>)\s*", "", line) for line in text.splitlines() if not re.fullmatch(r"[\s|:=_*-]*", line)])
    out: list[str] = []
    for line in lines:
        line = _ASIDE.sub(r", \1,", line)
        line = " ".join(re.sub(r"\*\*|__|[`|~]|(?<!\w)[*_]|[*_](?!\w)", " ", line).split())
        for part in re.split(r"(?<=[.!?])\s+", re.sub(r"(?:\s*,)+\s*(?=[.;:!?]|$)|,(?=\s*,)", "", re.sub(r"\s+([.,;:!?])", r"\1", line))):
            for piece in _pieces(part):
                if out and len(out[-1]) < MIN_SENTENCE and len(out[-1]) + len(piece) < MAX_SENTENCE:
                    out[-1] += " " + piece  # A voice model needs a few words to sound natural.
                elif re.search(r"\w", piece):
                    out.append(piece)
    # Each piece is a new take for the voice, with a mood of its own. Few long ones sound like one speaker, and start just as fast.
    joined: list[str] = []
    for piece in out:
        if joined and len(joined[-1]) < PASSAGE and len(joined[-1]) + len(piece) < MAX_SENTENCE:
            joined[-1] += " " + piece
        else:
            joined.append(piece)
    kept, used = [], 0
    for sentence in joined:
        used += len(sentence)
        if used > MAX_CHARS:
            return [*kept, REST]
        kept.append(sentence)
    return kept
