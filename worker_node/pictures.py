"""Pictures in the repo that a task names, for the model that can see (crew.py)."""

import re

from .paths import UnsafePath, inside

MOST, MAX_BYTES = 3, 5_000_000
_KINDS = (".png", ".jpg", ".jpeg", ".webp")


def named(tree, text: str) -> list[tuple[str, bytes]]:
    """(path, content), at most MOST. Only files git tracks, as for everything a model is shown."""
    asked, found = text.lower(), []
    for path in tree.tracked():
        low = path.lower()
        if not low.endswith(_KINDS) or not any(
                re.search(rf"(?<![\w./-]){re.escape(n)}(?![\w-])", asked) for n in {low, low.rsplit("/", 1)[-1]}):
            continue
        try:
            file = inside(tree.path, path)
            if file.stat().st_size <= MAX_BYTES:
                found.append((path, file.read_bytes()))
        except (OSError, UnsafePath):
            continue
        if len(found) == MOST:
            break
    return found
