"""The assistant's fixed commands: their fields, and finding one in a model's answer. Pure.

A model writes {"command": "...", ...}; this module decides whether that is a command at all. The
looking ones run in assistant_looks.py. WORKS change files in a copy, once the operator allowed it
(permits.py). The others only become a card (assistant_cards.py), whose button calls the normal route
from the operator's browser. There is no command, and none may be
added, that approves a plan, accepts a review, publishes, touches keys or permissions, removes a PC
or turns compute on.
"""

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .gate_models import CheckName

RunRef = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^([0-9a-fA-F]{4,32}|last)$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
RepoName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]

PathText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListRuns(_Command):
    state: Literal["all", "blocked", "unfinished", "finished"] = "all"


class ShowRun(_Command):
    run: RunRef = "last"


class WhyStopped(_Command):
    run: RunRef | None = None  # None: the newest blocked one.


class ListFolder(_Command):
    place: RepoName
    path: PathText = "."


class ReadFile(_Command):
    place: RepoName
    path: PathText
    from_line: int = Field(default=1, ge=1, le=1_000_000)


class Search(_Command):
    place: RepoName
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]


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
    "list_repos": (Nothing, '{"command": "list_repos"}  the repos and the folders on the PCs you may look into'),
    "list_folder": (ListFolder, '{"command": "list_folder", "place": "practice", "path": "src"}  what is in a repo or allowed folder; without path: its top'),
    "read_file": (ReadFile, '{"command": "read_file", "place": "practice", "path": "src/calc.py"}  from_line: 200 goes on at that line'),
    "search": (Search, '{"command": "search", "place": "practice", "text": "def add"}  finds the lines with this text, in every file'),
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


class WriteFile(_Command):
    place: RepoName
    path: PathText
    text: Annotated[str, StringConstraints(max_length=60_000)]


class ChangeFile(_Command):
    place: RepoName
    path: PathText
    old: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    new: Annotated[str, StringConstraints(max_length=20_000)]


class DeleteFile(_Command):
    place: RepoName
    path: PathText


class RenameFile(DeleteFile):
    to: PathText


class RunCheck(_Command):
    place: RepoName
    check: CheckName


class Todo(_Command):
    points: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]], Field(min_length=1, max_length=10)]


TODO = {"todo": (Todo, '{"command": "todo", "points": ["Read calc.py", "Correct add", "Run pytest"]}  your to-do list, for work of several steps')}


class TryApp(_Command):
    place: RepoName
    steps: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]], Field(max_length=10)] = []
    phone: bool = False


# Change something, only in a copy of a repo, and only after the operator allowed it (permits.py).
WORKS: dict[str, tuple[type[_Command], str]] = {
    "write_file": (WriteFile, '{"command": "write_file", "place": "practice", "path": "src/new.py"}  a new file; the whole text follows in one ``` block'),
    "change_file": (ChangeFile, '{"command": "change_file", "place": "practice", "path": "src/calc.py"}  then one ``` block with: a line <<<<<<< OLD, the exact old lines, a line =======, the new lines, a line >>>>>>> NEW'),
    "delete_file": (DeleteFile, '{"command": "delete_file", "place": "practice", "path": "src/old.py"}'),
    "rename_file": (RenameFile, '{"command": "rename_file", "place": "practice", "path": "a.py", "to": "b.py"}'),
    "run_check": (RunCheck, '{"command": "run_check", "place": "practice", "check": "pytest"}  or ruff, node-check, svg-build, or better one of the repo\'s own checks if list_repos names some'),
    "try_app": (TryApp, '{"command": "try_app", "place": "practice", "steps": ["open /login", "fill Name: Ann", "click Save"], "phone": false}  starts the app and tells you what is on the page and which errors it has; steps may be empty'),
}
_BODY = re.compile(r"^(?P<fence>`{3,}|~{3,})[^\n]*\n(?P<body>.*)^(?P=fence)[ \t]*$", re.M | re.S)
_SWAP = re.compile(r"\A\s*<{5,9} ?OLD[ \t]*\n(?P<old>.*?)^={5,9}[ \t]*\n(?P<new>.*?)^>{5,9} ?NEW[ \t]*\s*\Z", re.M | re.S)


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
ALL = {**LOOKS, **TODO, **WORKS, **CARDS}
_FENCE = re.compile(r"```[a-z]*\s*```", re.I)


class Malformed(ValueError):
    """The answer holds a command that cannot be used. The message is for the model."""


def _objects(text: str):
    """(value, start, end) of every JSON object in a text that has a "command" key."""
    decoder, at = json.JSONDecoder(strict=False), 0  # Models leave line breaks in strings as they are.
    while (at := text.find("{", at)) >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at += 1
            continue
        if isinstance(value, dict) and "command" in value:
            yield value, at, end
        at = end


def _contents(name: str, value: dict, after: str) -> None:
    """Takes a file's text from the block behind the command. A file inside JSON is where small models go wrong."""
    found = _BODY.search(after.replace("\r\n", "\n"))
    if not found:
        if name == "write_file" and "text" in value or "old" in value:
            return
        raise Malformed(f"{name}: the block with the text is missing, or its last line ``` is. Write it like this: {WORKS[name][1]}")
    if name == "write_file":
        value["text"] = found["body"]
        return
    swap = _SWAP.search(found["body"])
    if not swap:
        raise Malformed(f"{name}: the block needs the lines <<<<<<< OLD, ======= and >>>>>>> NEW. Write it like this: {WORKS[name][1]}")
    value["old"], value["new"] = swap["old"], swap["new"]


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
    done = value.pop("done", None)
    if not isinstance(name, str) or name not in ALL:
        raise Malformed("there is no such command. Known: " + ", ".join(ALL))
    if name in ("write_file", "change_file"):  # What follows is the file, which may hold anything.
        _contents(name, value, answer[end:])
        text = _FENCE.sub("", answer[:start]).strip().removesuffix("```json").strip()
    elif len(found) > 1:
        raise Malformed("write only one command at a time")
    try:
        # null means "left out" to many models.
        fields = ALL[name][0](**{k: v for k, v in value.items() if v is not None})
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])[:60]
        raise Malformed(f"{name}: {where}: {first['msg']}. Write it like this: {ALL[name][1]}") from None
    ticked = {"done": done} if type(done) is int else {}  # A point of its to-do list, with any command.
    return text, name, {**fields.model_dump(exclude_none=True), **ticked}
