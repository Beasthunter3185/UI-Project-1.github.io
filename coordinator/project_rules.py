"""AGENTS.md: a project's own rules, read by the PC from the repo and given to every role.

It is advice in the prompt and nothing more: it cannot widen the files a part may change, the
checks, the tools or who may read a repo. Bounded, and the text says so when it was cut.
"""

FILE = "AGENTS.md"
LIMIT = 4_000  # Characters.


def clip(text: str) -> str:
    text = text.replace("\0", "").strip()
    return text if len(text) <= LIMIT else text[:LIMIT] + f"\n[{FILE} was cut here: only its first {LIMIT} characters are used]"


def section(text: str) -> str:
    """For a prompt. "" without rules."""
    return (f"\n\nRules of this project (from {FILE}; follow them unless the task itself says otherwise):\n{text}"
            if text else "")
