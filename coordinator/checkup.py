"""Shared shape of a preflight check and how a list of them is printed. Pure.

Used by `python -m worker_node.preflight` (on a PC) and `python -m coordinator.setup_check`
(anywhere that can reach the coordinator). Messages are plain language and must never hold
a token, key or lease ID.
"""

import json
from enum import StrEnum

from pydantic import BaseModel


class Status(StrEnum):
    PASS = "pass"
    WARN = "warn"  # Works, but something will probably go wrong or be slow.
    FAIL = "fail"  # A run cannot work until this is fixed.
    SKIP = "skip"  # Not checked, because an earlier check failed or it does not apply.


class Check(BaseModel):
    name: str
    status: Status
    message: str
    fix: str = ""  # What to do about it, when status is warn or fail.


def passed(name: str, message: str) -> Check:
    return Check(name=name, status=Status.PASS, message=message)


def warned(name: str, message: str, fix: str = "") -> Check:
    return Check(name=name, status=Status.WARN, message=message, fix=fix)


def failed(name: str, message: str, fix: str = "") -> Check:
    return Check(name=name, status=Status.FAIL, message=message, fix=fix)


def skipped(name: str, message: str) -> Check:
    return Check(name=name, status=Status.SKIP, message=message)


def exit_code(checks: list[Check]) -> int:
    """1 if anything failed, else 0. Warnings do not fail the preflight."""
    return int(any(c.status == Status.FAIL for c in checks))


def verdict(checks: list[Check]) -> str:
    fails = sum(c.status == Status.FAIL for c in checks)
    warns = sum(c.status == Status.WARN for c in checks)
    if not fails and not warns:
        return "Ready: every check passed."
    parts = [f"{n} {one if n == 1 else many}" for n, one, many in
             ((fails, "problem to fix", "problems to fix"), (warns, "warning", "warnings")) if n]
    head = "Not ready" if fails else "Ready, with care"
    return f"{head}: {' and '.join(parts)}."


def render(title: str, checks: list[Check], as_json: bool = False) -> str:
    if as_json:
        return json.dumps({"title": title, "result": verdict(checks), "ready": not exit_code(checks),
                           "checks": [c.model_dump(mode="json") for c in checks]}, indent=2)
    width = max((len(c.name) for c in checks), default=0)
    lines = [title, ""]
    for c in checks:
        lines.append(f"{c.status.upper():<4}  {c.name:<{width}}  {c.message}")
        if c.fix and c.status in (Status.WARN, Status.FAIL):
            lines.append(f"{'':<4}  {'':<{width}}  -> {c.fix}")
    return "\n".join([*lines, "", verdict(checks)])
