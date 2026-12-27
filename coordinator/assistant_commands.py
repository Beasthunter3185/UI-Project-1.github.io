"""The assistant's fixed commands: their fields, and finding one in a model's answer. Pure.

A model writes {"command": "...", ...}; this module decides whether that is a command at all. The
looking ones run in assistant_looks.py. The others only become a card (assistant_cards.py), whose
button calls the normal route from the operator's browser. There is no command, and none may be
added, that approves a plan, accepts a review, publishes, touches keys or permissions, removes a PC
or turns compute on.
"""

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

RunRef = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^([0-9a-fA-F]{4,32}|last)$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
RepoName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListRuns(_Command):
    state: Literal["all", "blocked", "unfinished", "finished"] = "all"


class ShowRun(_Command):
    run: RunRef = "last"


class WhyStopped(_Command):
    run: RunRef | None = None  # None: the newest blocked one.


class Nothing(_Command):
    pass


LOOKS: dict[str, tuple[type[_Command], str]] = {
    "list_runs": (ListRuns, '{"command": "list_runs", "state": "all"}  state: all, blocked, unfinished or finished'),
    "show_run": (ShowRun, '{"command": "show_run", "run": "2c99156a"}  what happened in one run; "last" is the newest'),
    "why_stopped": (WhyStopped, '{"command": "why_stopped", "run": "2c99156a"}  without run, or "last": the newest stopped one'),
    "needs_you": (Nothing, '{"command": "needs_you"}  what waits for the operator'),
    "pcs": (Nothing, '{"command": "pcs"}  the PCs: online, compute on or off, what they work on'),
    "limits": (Nothing, '{"command": "limits"}  how much of their limits the cloud providers have left'),
    "model_tests": (Nothing, '{"command": "model_tests"}  which cloud models passed their test'),
    "list_plans": (Nothing, '{"command": "list_plans"}  the plans, with their ids'),
    "help": (Nothing, '{"command": "help"}  what this system does and where its buttons are'),
}


class DraftPlan(_Command):
    text: Text
    repo: RepoName | None = None


class CopyPlan(_Command):
    plan: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9a-fA-F]{4,32}$")]


class FillRun(_Command):
    text: Text
    repo: RepoName | None = None


class StopPcWork(_Command):
    pass


class Unblock(_Command):
    run: RunRef
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    add_retries: int = Field(default=1, ge=0, le=10)


class RemoveRun(_Command):
    run: RunRef


class FixRun(_Command):
    run: RunRef
    text: Text


CARDS: dict[str, tuple[type[_Command], str]] = {
    "draft_plan": (DraftPlan, '{"command": "draft_plan", "text": "what to build", "repo": "name"}  for bigger work; leave repo out if there is none'),
    "copy_plan": (CopyPlan, '{"command": "copy_plan", "plan": "1a2b3c4d"}'),
    "fill_run": (FillRun, '{"command": "fill_run", "text": "one small task", "repo": "name"}  fills in the form, so the operator can change it'),
    "start_run": (FillRun, '{"command": "start_run", "text": "one small task", "repo": "name"}'),
    "stop_pc_work": (StopPcWork, '{"command": "stop_pc_work"}  turns compute off on every PC'),
    "unblock": (Unblock, '{"command": "unblock", "run": "2c99156a", "note": "advice for the next try", "add_retries": 1}'),
    "fix_run": (FixRun, '{"command": "fix_run", "run": "2c99156a", "text": "what is wrong"}  a new run that corrects a finished one'),
    "remove_run": (RemoveRun, '{"command": "remove_run", "run": "2c99156a"}  stops and hides a run; it can be restored'),
}
ALL = {**LOOKS, **CARDS}
_FENCE = re.compile(r"```[a-z]*\s*```", re.I)


class Malformed(ValueError):
    """The answer holds a command that cannot be used. The message is for the model."""


def _objects(text: str):
    """(value, start, end) of every JSON object in a text that has a "command" key."""
    decoder, at = json.JSONDecoder(), 0
    while (at := text.find("{", at)) >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at += 1
            continue
        if isinstance(value, dict) and "command" in value:
            yield value, at, end
        at = end


def find(answer: str) -> tuple[str, str | None, dict]:
    """(the text without the command, command name or None, checked fields)."""
    found = list(_objects(answer))
    if not found:
        if re.search(r'\{\s*"command"\s*:', answer):
            raise Malformed("the command is not valid JSON")
        return answer.strip(), None, {}
    value, start, end = found[0]
    text = _FENCE.sub("", answer[:start] + answer[end:]).strip()
    name = value.pop("command")
    if not isinstance(name, str) or name not in ALL:
        raise Malformed("there is no such command. Known: " + ", ".join(ALL))
    if len(found) > 1:
        raise Malformed("write only one command at a time")
    try:
        # null means "left out" to many models.
        fields = ALL[name][0](**{k: v for k, v in value.items() if v is not None})
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])[:60]
        raise Malformed(f"{name}: {where}: {first['msg']}. Write it like this: {ALL[name][1]}") from None
    return text, name, fields.model_dump(exclude_none=True)
