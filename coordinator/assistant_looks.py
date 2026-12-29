"""What the assistant's looking commands find. Read-only: every function only selects.

A result is a list of lines. A line that says something about a repo names that repo, so that
assistant_prompt.py can leave it out for a cloud model if the repo is private, and put `public` in
its place. Functions take a connection inside Database.transaction().
"""

import time

from pydantic import BaseModel

from . import actions, closing_report, db, model_check, node_store, providers, run_story, schematics, sources
from .assistant_commands import ALL

MAX_RUNS, MAX_STEPS = 15, 14
HELP = """This system builds software with models on the operator's PCs and with free cloud models.
Tabs: Stage (what runs now), Nodes & Tok/s (the PCs, turn compute on or off), DAG & Loops (every run, its story and results), Build (start a small task, or plan bigger work), Alerts (approve plans, read what stopped), Settings (models per role, provider keys, GitHub, tools, sign-in).
A run: a developer model writes, a tester and a contrarian review. In a repo your PC also runs the checks. A stopped run is BLOCKED until the operator presses Unblock or removes it.
The assistant can also list, read and search the repos added here and folders the owner allowed in Agent Worker on a PC (section 8). It sees what is committed on the repo's main branch.
A plan is only text until it is handed off and approved in Alerts.
The assistant cannot approve, accept a review, publish, change keys or permissions, remove a PC or turn compute on. Those are buttons in the tabs above."""


class Line(BaseModel):
    text: str
    repo: str | None = None  # The repo this line says something about.
    public: str = ""         # Shown instead when that repo is private and a cloud model reads it.


class Found(BaseModel):
    lines: list[Line]
    about: str | None = None  # The one repo the whole question is about.


class NotFound(ValueError):
    """Safe to show to the model."""


def ago(at: float) -> str:
    seconds = max(0, time.time() - at)
    for size, name in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            return f"{int(seconds // size)} {name}(s) ago"
    return "just now"


def _runs(conn, where: str = "1", *args) -> list:
    return conn.execute(f"SELECT * FROM runs WHERE removed_at IS NULL AND {where} "
                        "ORDER BY created_at DESC LIMIT ?", (*args, MAX_RUNS)).fetchall()


def run_of(conn, ref: str | None, blocked: bool = False):
    """The run a reference means. None or "last": the newest, with `blocked` the newest blocked one if any."""
    if ref in (None, "last"):
        found = (_runs(conn, "stage = 'BLOCKED'") if blocked else []) or _runs(conn)
        if not found:
            raise NotFound("there are no runs yet")
        return found[0]
    found = _runs(conn, "run_id LIKE ? || '%'", ref.lower())
    if len(found) != 1:
        raise NotFound(f"there is no run {ref}; list_runs shows the ids" if not found
                       else f"{ref} fits several runs; give more of the id")
    return found[0]


def _repo_names(conn) -> dict[str, str]:
    return {r["repo_id"]: r["name"] for r in conn.execute("SELECT repo_id, name FROM repos")}


def _run_line(run, names: dict) -> Line:
    head = f"{run['run_id'][:8]}: {run['stage']}, {ago(run['updated_at'])}"
    repo = f", repo {names.get(run['repo_id'], '?')}" if run["repo_id"] else ""
    return Line(text=f'{head}{repo}: "{run["topic"]}"', repo=run["repo_id"], public=f"{head} (private repo)")


def _list_runs(conn, app, state: str) -> Found:
    where = {"all": "1", "blocked": "stage = 'BLOCKED'", "finished": "status = 'completed'",
             "unfinished": "status != 'completed'"}[state]
    names = _repo_names(conn)
    return Found(lines=[_run_line(r, names) for r in _runs(conn, where)] or [Line(text="No runs.")])


def _story(conn, app, run, steps: int) -> Found:
    story, repo, head = run_story.tell(conn, run["run_id"]), run["repo_id"], _run_line(run, _repo_names(conn))
    texts = [story.headline, *([f"Next: {story.next_step}"] if story.next_step else [])]
    texts += [f"Open: {i.detail}" for i in actions.list_items(conn, run_id=run["run_id"]) if i.detail]
    texts += [f"- {ago(s.at)}, {s.who}: {s.what}" for s in story.steps[-steps:]]
    report = closing_report.write(conn, app.state.runs_root, run["run_id"])
    texts += [f"{s.title}: {'; '.join(x.rstrip('.') for x in s.lines[:8])}." for s in report.sections] if report else []
    return Found(lines=[head, *(Line(text=t, repo=repo) for t in texts)], about=repo)


def _show_run(conn, app, run: str) -> Found:
    return _story(conn, app, run_of(conn, run), MAX_STEPS)


def _why_stopped(conn, app, run: str | None = None) -> Found:
    row = run_of(conn, run, blocked=True)
    found = _story(conn, app, row, 6)
    if row["status"] == "completed":
        found.lines.insert(1, Line(text="This run did not stop early: it finished. No run is blocked by it and there is nothing to unblock. "
                                        "Warnings of its reviewers are remarks, not errors.", repo=row["repo_id"]))
    return found


def _needs_you(conn, app) -> Found:
    lines = []
    for item in actions.list_items(conn):
        run = db.run_row(conn, item.run_id) if item.run_id else None
        what = run_story.ITEMS.get(item.trigger, str(item.trigger))
        about = f' ({run["run_id"][:8]}: "{run["topic"]}")' if run else ""
        lines.append(Line(text=f"- {what}{about}: {item.detail}", repo=run and run["repo_id"],
                          public=f"- {what} (run {run['run_id'][:8]}, private repo)" if run else ""))
    return Found(lines=lines or [Line(text="Nothing waits for the operator.")])


def _pcs(conn, app) -> Found:
    lines = []
    for node in node_store.list_nodes(conn):
        task = conn.execute("SELECT t.role, t.run_id FROM leases l JOIN tasks t USING (task_id) WHERE l.node_id = ? "
                            "AND t.status = 'leased'", (node.node_id,)).fetchone()
        text = f"- {node.node_id}: " + ("online" if node.online else f"offline, last seen {ago(node.seen_at)}")
        text += f", compute {'ON' if node.compute_enabled else 'OFF'}"
        if node.online and node.load and node.load.waiting:
            text += f", its model takes no work now ({node.load.waiting})"
        if node.active_model:
            text += f", model {node.active_model}"
        text += f", may do: {', '.join(node.approved_roles) or 'only developer work'}"
        if task:
            text += f", works on the {task['role'] or 'task'} step" + (f" of run {task['run_id'][:8]}" if task["run_id"] else "")
        lines.append(Line(text=text))
    return Found(lines=lines or [Line(text="No PC is connected.")])


def _limits(conn, app) -> Found:
    enabled = {r["provider_id"] for r in conn.execute("SELECT provider_id FROM providers WHERE enabled = 1")}
    lines = []
    for p in app.state.limits.snapshot(conn):
        cap = f" of {p['daily_requests']}" if p["daily_requests"] else ""
        text = f"- {p['label']}: " + ("on" if p["provider_id"] in enabled else "switched off")
        text += f", {p['day_requests']}{cap} requests and {p['day_tokens']} tokens today, at most {p['rpm']} a minute"
        if p["day_opens_at"]:
            text += f", its day is used up for {max(1, round((p['day_opens_at'] - time.time()) / 60))} more minutes"
        elif p["cooldown_until"]:
            text += ", pausing now because it said it is over its limit"
        lines.append(Line(text=text))
    return Found(lines=lines or [Line(text="No cloud providers.")])


def _model_tests(conn, app) -> Found:
    lines = []
    for (provider_id, model), check in model_check.stored(conn).items():
        why = f": {check.reason}" if check.reason else ""
        lines.append(Line(text=f"- {providers.get_row(conn, provider_id)['label']}, {model}: {check.status}{why}"))
    return Found(lines=lines or [Line(text="No cloud model has been tried yet (Settings, Models, Try this model).")])


def _list_plans(conn, app) -> Found:
    lines = []
    for plan in schematics.list_all(conn, MAX_RUNS, archived=False):
        repos = [r["repo_id"] for r in sources.rows(conn, plan.session_id)]
        # A plan of several repos is as private as its most private one.
        private = conn.execute("SELECT r.repo_id FROM schematic_sources s JOIN repos r USING (repo_id) WHERE "
                               "s.session_id = ? AND r.allow_cloud_review = 0", (plan.session_id,)).fetchone()
        head = f"- {plan.session_id[:8]}: {plan.status}, version {plan.latest_version}"
        lines.append(Line(text=f'{head}: "{plan.title}"', public=f"{head} (private repo)",
                          repo=private[0] if private else repos[0] if repos else None))
    return Found(lines=lines or [Line(text="No plans.")])


def _help(conn, app) -> Found:
    return Found(lines=[Line(text=HELP), Line(text="Commands: " + ", ".join(ALL))])


def _list_repos(conn, app) -> Found:
    from . import desk  # Lazy: it uses Found and Line from here.
    return desk.list_repos(conn, app)


_RUN = {"list_runs": _list_runs, "show_run": _show_run, "why_stopped": _why_stopped, "needs_you": _needs_you,
        "pcs": _pcs, "limits": _limits, "model_tests": _model_tests, "list_plans": _list_plans, "help": _help, "list_repos": _list_repos}


def run(conn, app, name: str, fields: dict) -> Found:
    try:
        found = _RUN[name](conn, app, **fields)
    except NotFound as exc:
        found = Found(lines=[Line(text=f"Not found: {exc}.")])
    # Reviews and check output are quoted in here; a key in them must not go to a model or a page.
    return Found(about=found.about, lines=[Line(**schematics.scrub(line.model_dump())) for line in found.lines])


def plan_of(conn, ref: str):
    rows = conn.execute("SELECT session_id FROM schematic_sessions WHERE session_id LIKE ? || '%' LIMIT 2",
                        (ref.lower(),)).fetchall()
    if len(rows) != 1:
        raise NotFound(f"there is no plan {ref}" if not rows else f"{ref} fits several plans")
    return schematics.get(conn, rows[0][0])
