"""The prompt of a schematic reply: rules, plan, file names, chat and the request.

Functions take a connection inside Database.transaction().
"""

import json

from . import (app_config, model_options, project_checks, project_rules, prompt_budget, providers, repo_listing, repo_looks, repos, schematics,
               sources)

RULES = ("You help plan a software task before anyone starts it. You cannot run anything, and you know only the "
         "code that is shown here, so say what you assume instead of inventing file contents.")
ASK = {
    "chat": "Reply to the last message. Be brief and concrete, and ask what you need to know.",
    "critique": ("Argue against the current draft: missing parts, wrong order, unsafe "
                 "assumptions, untestable goals. List the most serious problems first."),
    "draft": (
        "Write the plan as one JSON object and nothing else:\n"
        '{"summary": "...", "parts": [{"id": "lower-case-id", "goal": "...", '
        '"files": ["relative/path.py"], "invariants": ["..."], "risks": ["..."], '
        '"checks": ["pytest"], "depends_on": [], '
        '"roles": ["developer", "tester", "contrarian"]}], "open_questions": [{"question": "...", "suggested": "the answer you would take"}]}\n'
        "1 to 20 parts. Keep each part small: one purpose, few files, reviewable in one go. checks may only hold: " + ", ".join(app_config.CHECK_NAMES) + ". "
        "depends_on holds ids of other parts. In a repo, all parts are merged and checked together at the end."),
}
NAMES_SHARE = 4  # File names may take a quarter of the prompt.
SMALLEST = 200   # Fewer characters than this are not worth a list.


def _ask(mode: str, found: list, options: dict, own: dict[str, list[str]]) -> str:
    """own: the checks a repo brings along (project_checks.py), by the repo's name."""
    text = ASK[mode]
    for name, checks in own.items() if mode == "draft" else ():
        text += f"\nParts of {name} should use its own checks instead: {', '.join(checks)}."
    if mode == "draft" and found:
        text += ('\nAdd "fixes_bug": true to a part that repairs reported wrong behaviour. Then a new test that shows the bug is written '
                 "and checked before the fix, so put in its goal what is wrong, how to see it, and what should happen instead.")
    if mode == "draft" and len(found) > 1:
        text += ('\nThe plan covers several repos. Give every part a "source": one of '
                 + ", ".join(r["name"] for r in found)
                 + ". depends_on may only name parts of the same repo.")
    if mode == "draft" and options:
        text += ('\nYou may add "models": {"developer": "m1"} to a part, with a code from this list, '
                 "for the roles named there. Leave it out if you have no reason.\n"
                 + model_options.text(options))
    return text


def _listing(name: str, found: dict, about: str, room: int) -> str:
    """Names that fit: those the chat or the plan mentions first, then the ones near the top."""
    head = f"Files in {name} (names only):\n"
    order = sorted(found["paths"], key=lambda p: (
        p.lower().rsplit("/", 1)[-1] not in about, p.count("/"), p))
    used, shown = len(head) + 40, []  # 40: the note about what is left out.
    for path in order:
        if used + len(path) + 1 > room:
            break
        used += len(path) + 1
        shown.append(path)
    more = found["total"] - len(shown)
    return head + "\n".join(shown) + (f"\n(and {more} more)" if more > 0 else "") if shown else ""


def _files(conn, found: list, about: str, room: int) -> str:
    listed = [(r["name"], names) for r in found
              if (names := repo_listing.names(conn, r["repo_id"], repo_listing.ref_of(r)))]
    each = room // max(len(listed), 1)
    texts = [_listing(name, names, about.lower(), each) for name, names in listed] \
        if each >= SMALLEST else []
    return "".join(f"{text}\n\n" for text in texts if text)


def build(conn, message, options: dict, limit: int, chat_limit: int | None = None,
          cloud: bool = False) -> str:
    """Raises ProviderConflict, so the next list entry is tried, if the plan does not fit."""
    session, found = schematics.get(conn, message["session_id"]), sources.rows(conn, message["session_id"])
    # A plan a model wrote is in the draft already; repeating it would push out real messages.
    chat = "\n\n".join(
        f"{m.role}: " + (f"(wrote plan version {m.draft_version})" if m.draft_version else m.content)
        for m in schematics.messages(conn, session.session_id) if m.status == "done" and m.content)
    saved = schematics.draft(conn, session.session_id, message["base_version"])
    plan = json.dumps(saved.draft.model_dump(mode="json", exclude={"parts": {
        "__all__": {"role_models"}}}), separators=(",", ":"), ensure_ascii=False) if saved else "none yet"
    before = f"{RULES}\n\nTask: {session.title}\n\nCurrent draft: {plan}\n\n"
    if repo_looks.may_read(found, cloud):  # AGENTS.md is contents, so the names' permission is not enough.
        for r in found:
            listed = repo_listing.names(conn, r["repo_id"], repo_listing.ref_of(r))
            before += project_rules.section(listed["rules"]).lstrip() + "\n\n" if listed and listed["rules"] else ""
    own = {r["name"]: checks for r in found if (checks := project_checks.names(conn, repos.row(conn, r["repo_id"])["root_path"]))}
    after = f"\n\n{_ask(message['mode'], found, options, own)}"
    room = limit - len(before) - len(after) - min(len(chat), prompt_budget.MIN_CHAT) - len(repo_looks.OFFER) - 200
    after = repo_looks.text(conn, message, found, cloud, room) + after
    # Names are a help, not a must: they only take room the plan and the newest chat leave.
    spare = limit - len(before) - len(after) - min(len(chat), prompt_budget.MIN_CHAT) - 20
    names = _files(conn, found, chat + plan, min(limit // NAMES_SHARE, spare))
    try:
        prompt, dropped = prompt_budget.fit(f"{before}{names}Conversation:\n", chat, after,
                                            limit, chat_limit)
    except prompt_budget.PromptTooLarge as exc:
        raise providers.ProviderConflict(str(exc)) from None
    # Still pending, so it may change; the last model asked is the one whose values stay.
    conn.execute("UPDATE schematic_messages SET dropped_chars = ?, model_options = ? "
                 "WHERE message_id = ?", (dropped, json.dumps(options), message["message_id"]))
    return prompt
