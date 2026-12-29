"""The card under an answer that proposes something. Nothing here changes anything.

Built when the page asks for it, from the checked fields and what the database says now, never from
the model's own words. A text the model wrote for you to start is shown whole, marked as such.
Functions take a connection inside Database.transaction().
"""

from pydantic import BaseModel, Field

from . import app_config, fix_run, node_store, project_checks
from .assistant_looks import NotFound, plan_of, run_of


class Card(BaseModel):
    command: str
    title: str
    lines: list[str] = Field(default_factory=list)
    text: str = ""      # What would be built, in the model's words.
    button: str = ""
    off: str = ""       # Why the button cannot be used now.
    pressed: bool = False
    fields: dict = Field(default_factory=dict)  # What the page sends. Full ids, checked here.


def _repo(conn, name: str | None):
    """Names only from the list of repos: a model's near miss must not pick another one."""
    if not name:
        return None
    row = conn.execute("SELECT * FROM repos WHERE lower(name) = lower(?)", (name,)).fetchone()
    if row is None:
        raise NotFound(f'there is no repo called "{name}"; choose one under Build')
    return row


def _work(conn, title: str, button: str, fields: dict, lines: list[str]) -> Card:
    repo = _repo(conn, fields.get("repo"))
    where = f"Repo {repo['name']}, starting from {repo['default_branch']}." if repo else "No repo: the result is text and files to save."
    return Card(command="", title=title, button=button, text=fields["text"], lines=[where, *lines],
                fields={"text": fields["text"], "repo_id": repo["repo_id"] if repo else ""})


def _draft_plan(conn, fields: dict) -> Card:
    return _work(conn, "Make a plan for this", "Make the plan", fields,
                 ["Makes an open plan and shows it. Nothing runs until you hand it off and approve it."])


def _fill_run(conn, fields: dict) -> Card:
    return _work(conn, "Fill in the Build form", "Open in Build", fields, ["Nothing starts. You can change everything first."])


def _start_run(conn, fields: dict) -> Card:
    settings, repo = app_config.load(conn), _repo(conn, fields.get("repo"))
    lines = ["Uses the options that stand under Build: models, reviews and retries."]
    if repo:
        checks = project_checks.usual(conn, repo["root_path"], settings.default_checks) or [c for c in settings.allowed_checks if c == "pytest"]
        lines.append(f"Your PC runs code a model wrote. Checks: {', '.join(checks) or 'none ticked, so it will ask'}.")
    return _work(conn, "Start this task now", "Start it", fields, lines)


def _copy_plan(conn, fields: dict) -> Card:
    plan = plan_of(conn, fields["plan"])
    return Card(command="", title="Copy a plan", button="Copy it", fields={"session_id": plan.session_id},
                lines=[f'"{plan.title}", version {plan.latest_version}. The chat does not come along.'],
                off="" if plan.latest_version else "This plan has nothing written yet.")


def _stop_pc_work(conn, fields: dict) -> Card:
    on = [n.node_id for n in node_store.list_nodes(conn) if n.compute_enabled]
    return Card(command="", title="Stop PC work", button="Stop", off="" if on else "Compute is already off everywhere.",
                lines=[f"Turns compute off on {', '.join(on)}. Work in progress goes back in the queue. Cloud calls go on."] if on else [])


def _unblock(conn, fields: dict) -> Card:
    run = run_of(conn, fields["run"], blocked=True)
    note, retries = fields.get("note", ""), fields.get("add_retries", 1)
    return Card(command="", title="Unblock a run", button="Unblock",
                off="" if run["stage"] == "BLOCKED" else "This run is not blocked.",
                lines=[f'"{run["topic"]}" ({run["run_id"][:8]}). Its failed tasks run again, with {retries} more {"retry" if retries == 1 else "retries"}.',
                       *([f"Note kept with the run: {note}"] if note else [])],
                fields={"run_id": run["run_id"], "note": note, "add_retries": retries})


def _fix_run(conn, fields: dict) -> Card:
    run = run_of(conn, fields["run"])
    return Card(command="", title="Correct a finished run", button="Start the fix", text=fields["text"], off=fix_run.problem(conn, run),
                lines=[f'"{run["topic"]}" ({run["run_id"][:8]}). A new run starts from its result and gets its goal and last review. The finished run stays as it is.',
                       *(["Your PC runs code a model wrote, with the same checks as before."] if run["repo_id"] else [])],
                fields={"run_id": run["run_id"], "text": fields["text"]})


def _remove_run(conn, fields: dict) -> Card:
    run = run_of(conn, fields["run"])
    return Card(command="", title="Remove a run", button="Remove", fields={"run_id": run["run_id"]},
                lines=[f'"{run["topic"]}" ({run["run_id"][:8]}). Its work stops and it is hidden. You can restore it under DAG & Loops.'])


_CARDS = {"draft_plan": _draft_plan, "fill_run": _fill_run, "start_run": _start_run, "copy_plan": _copy_plan,
          "stop_pc_work": _stop_pc_work, "unblock": _unblock, "remove_run": _remove_run, "fix_run": _fix_run}


def view(conn, name: str, fields: dict, pressed: bool) -> Card:
    try:
        card = _CARDS[name](conn, fields)
    except NotFound as exc:
        if pressed:  # A removed run, say, is no longer found.
            return Card(command=name, title="Done", off="Done.", pressed=True)
        card = Card(command="", title="This cannot be done", off=f"{str(exc)[:1].upper()}{str(exc)[1:]}.")
    return card.model_copy(update={"command": name, "pressed": pressed, "off": "Done." if pressed else card.off})


def pin(conn, name: str, fields: dict) -> dict:
    """Fields as they are kept: "last" becomes the run it means now, not the newest one later on."""
    if "run" not in fields:
        return fields
    try:
        return {**fields, "run": run_of(conn, fields["run"], blocked=name == "unblock")["run_id"]}
    except NotFound:
        return fields
