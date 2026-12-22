"""Which files a repo task may change. Pure, and shared with the worker.

The list is fixed when the task is created (tasks.allowed_files). Paths match exactly, letter
case included. No list means no limit. The worker checks before it writes and again before it
commits; the coordinator checks what the worker reports before it accepts any check results.
"""

import json
from collections.abc import Iterable
from typing import Annotated

from pydantic import BeforeValidator, Field

from .names import RelativeFile

SHOWN = 10  # Paths named in one message.

AllowedFiles = Annotated[list[RelativeFile], Field(min_length=1, max_length=40)]
# As read from the database, where it is JSON text.
StoredFiles = Annotated[list[str] | None,
                        BeforeValidator(lambda v: json.loads(v) if isinstance(v, str) else v)]


def dump(allowed: list[str] | None) -> str | None:
    return json.dumps(allowed) if allowed else None


def problem(changed: Iterable[str] | None, allowed: list[str] | None) -> str | None:
    """Why this change is refused, or None if it is within the scope."""
    if not allowed:
        return None
    if changed is None:
        return ("file scope: the worker did not say which files it changed; "
                "update the worker on the PC")
    outside = sorted(set(changed) - set(allowed))
    if not outside:
        return None
    more = f" and {len(outside) - SHOWN} more" if len(outside) > SHOWN else ""
    return (f"file scope: not allowed to change {', '.join(outside[:SHOWN])}{more}. "
            f"Allowed: {', '.join(allowed)}")
