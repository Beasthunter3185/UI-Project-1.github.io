"""How long a model should think before it answers. Pure: no network, no files.

`decide` picks one of our own levels from the kind of work. `for_ollama` turns it into the nearest
value the model really has (`/api/show`, "thinking"), because every model names its levels
differently and Ollama refuses a level on a model that cannot think.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field


class Skill(StrEnum):
    SEE = "see"        # Describe a picture.
    PLAN = "plan"      # Think ahead for another model.
    CODE = "code"
    REVIEW = "review"
    CHAT = "chat"      # Any other text.


class Effort(StrEnum):
    EASY = "easy"
    NORMAL = "normal"
    HARD = "hard"


class Level(StrEnum):
    OFF = "off"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    MAX = "max"


class Abilities(BaseModel):
    """What Ollama says about a model. values None: it lists no levels (an older Ollama)."""
    capabilities: list[str] = Field(default_factory=list)
    values: list[bool | str] | None = None


_LADDER = list(Level)
_BASE = {  # Easy, normal, hard.
    Skill.SEE: (Level.OFF, Level.OFF, Level.OFF),  # Reading a picture gains nothing from it.
    Skill.PLAN: (Level.LOW, Level.MEDIUM, Level.HIGH),
    Skill.CODE: (Level.LOW, Level.MEDIUM, Level.HIGH),
    Skill.REVIEW: (Level.LOW, Level.MEDIUM, Level.HIGH),
    Skill.CHAT: (Level.OFF, Level.LOW, Level.MEDIUM),
}
# Names models use, on one scale. Others are ignored: their place on it is unknown.
_RANK = {"off": 0, "none": 0, "minimal": 0.5, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}
_WANTED = {Level.OFF: 0, Level.LOW: 1, Level.MEDIUM: 2, Level.HIGH: 3, Level.MAX: 5}


_CLOSED = re.compile(r"^[ \t]*</think>[ \t]*\r?$", re.MULTILINE)


def split(text: str) -> tuple[str, str]:
    """(reasoning, answer) of a text in which Ollama left the reasoning. It takes it out only if the
    model's template names it, which many downloads from Hugging Face do not. The opening tag is
    usually missing: it was the end of the prompt. Then only a closing tag on a line of its own
    counts, because an answer may well write about such tags."""
    start = text.lstrip()
    if start.startswith("<think>"):
        thought, _, answer = start.removeprefix("<think>").partition("</think>")
        return thought.strip(), answer.lstrip()  # Never closed: there is no answer.
    found = _CLOSED.search(text)
    return (text[:found.start()].strip(), text[found.end():].lstrip()) if found else ("", text)


def decide(skill: Skill, effort: Effort, failures: int = 0, cut_off: bool = False) -> Level:
    """One step more after each failed attempt. One step less if the last answer ran out of room:
    thinking uses the same context as the answer, so more of it would only cut off more."""
    start = _LADDER.index(_BASE[skill][list(Effort).index(effort)])
    if skill == Skill.SEE:
        return Level.OFF
    step = -1 if cut_off else min(failures, 2)
    return _LADDER[max(0, min(len(_LADDER) - 1, start + step))]


def for_ollama(level: Level, found: Abilities) -> bool | str | None:
    """The value for Ollama's `think`, or None to send nothing and leave the model as it is."""
    if found.values is None:  # Without a list only on and off are safe.
        return level != Level.OFF if "thinking" in found.capabilities else None
    names = {_RANK[v.lower()]: v for v in found.values if isinstance(v, str) and v.lower() in _RANK}
    if False in found.values:
        names[0] = False
    if not any(rank > 0 for rank in names):  # On and off only, or no thinking at all.
        if True not in found.values or False not in found.values:
            return None
        return level != Level.OFF
    want = _WANTED[level]
    return names[min(names, key=lambda rank: (abs(rank - want), rank))]  # A tie goes to the shorter one.
