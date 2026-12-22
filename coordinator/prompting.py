"""Prompt building and verdict parsing, shared by local workers and the cloud runner."""

import re

from .models import Verdict

_REVIEW_PROMPT = "\n\nEnd with one line: VERDICT: PASS, WARN, FAIL or BLOCK."
# The last line of a review. Models decorate it ("**Verdict:** WARN."), put it after a sentence
# or give the bare word, so all of those count. "VERDICT: not PASS" and an echo of the
# instruction above do not: only decoration may stand between the parts, and nothing after.
_VERDICT_LINE = re.compile(r"(?:.*\b(?:VERDICT)[\s*_`]*:|[#>\s*_`]*)[\s*_`]*"
                           r"\b(PASS|WARN|FAIL|BLOCK)\b[\s*_`.!]*", re.I)


def build_prompt(prompt: str, critique: str | None, review: bool, work: str) -> str:
    if critique:
        prompt += "\n\nA reviewer rejected the previous answer. Address this:\n" + critique
    if work:
        prompt += "\n\nWork to review:\n" + work
    return prompt + (_REVIEW_PROMPT if review else "")


def judge(response: str, review: bool, truncated: bool = False) -> tuple[Verdict, str]:
    """An empty answer fails. A review takes the verdict from its last line.

    truncated: the model hit its output limit. A review that never got to its verdict is no
    review, so it fails instead of passing with a warning.
    """
    if not response.strip():
        return Verdict.FAIL, ("model used its whole output limit before answering" if truncated
                              else "model returned an empty response")
    if not review:
        return (Verdict.WARN, "answer was cut off at the output limit") if truncated \
            else (Verdict.PASS, "")
    found = _VERDICT_LINE.fullmatch(response.strip().splitlines()[-1].strip()[-200:])
    if found is None and truncated:
        return Verdict.FAIL, "review was cut off before its verdict"
    if found is None:
        return Verdict.WARN, "review gave no verdict line"
    return Verdict(found[1].upper()), "verdict given by the reviewing model"
