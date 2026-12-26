"""Prompt building and verdict parsing, shared by local workers and the cloud runner."""

import re

from .models import Verdict

_REVIEW_PROMPT = """

Judge only what the original request asks for. Ideas beyond it are not failures.
- PASS: it does what was asked.
- WARN: it does what was asked, and you have optional improvements, a doubt, or had to guess what was meant.
- FAIL: a stated requirement is missed, or you can name an input and the wrong result it gives.
- BLOCK: only a person can settle it. Name the exact danger, or the two stated requirements that conflict.
Never BLOCK or FAIL because the request might have meant something else. Say that under WARN.
For FAIL or BLOCK, first write the line PROBLEMS: and then each problem on its own numbered line.
End with one line, with nothing after the verdict: VERDICT: PASS, WARN, FAIL or BLOCK."""
NO_VERDICT = "review gave no verdict line"
_WORD = r"\b(PASS|WARN|FAIL|BLOCK)\b[\s*_`.!]*"
# The last line of a review. Models decorate it ("**Verdict:** WARN."), put it after a sentence
# or give the bare word, so all of those count. "VERDICT: not PASS" and an echo of the
# instruction above do not: only decoration may stand between the parts.
_VERDICT_LINE = re.compile(r"(?:.*\b(?:VERDICT)[\s*_`]*:|[#>\s*_`]*)[\s*_`]*" + _WORD, re.I)
# Models also explain on the same line: "VERDICT: FAIL (two tests are wrong)". This needs the
# word VERDICT and a bracket, dash, colon or semicolon first, never a comma or "or".
_EXPLAINED = re.compile(r"[#>\s*_`]*VERDICT[\s*_`]*:[\s*_`]*" + _WORD + r"(?:[(\[:;\u2013\u2014]|-\s).*", re.I)


def verdict_question(review: str) -> str:
    """Asked once when a review has no readable verdict. Only its end, to fit any context."""
    return ("A code review is below. Reply with exactly one line that matches its conclusion, "
            "and nothing else: VERDICT: PASS, WARN, FAIL or BLOCK.\n\nReview:\n" + review[-6000:])


def build_prompt(prompt: str, critique: str | None, review: bool, work: str) -> str:
    if critique:
        prompt += "\n\nA reviewer rejected the previous answer. Address this:\n" + critique
    if work:
        prompt += "\n\nWork to review:\n" + work
    return prompt + (_REVIEW_PROMPT if review else "")


def judge(response: str, review: bool, truncated: bool = False) -> tuple[Verdict, str]:
    """An empty answer fails. A review takes the verdict from its last line.

    truncated: the model hit its output limit. A review that never got to its verdict is no
    review, so it fails and is tried again.
    """
    if not response.strip():
        return Verdict.FAIL, ("model used its whole output limit before answering" if truncated
                              else "model returned an empty response")
    if not review:
        return (Verdict.WARN, "answer was cut off at the output limit") if truncated \
            else (Verdict.PASS, "")
    last = response.strip().splitlines()[-1].strip()
    found = _VERDICT_LINE.fullmatch(last[-200:]) or _EXPLAINED.fullmatch(last[:400])
    if found is None and truncated:
        return Verdict.FAIL, "review was cut off before its verdict"
    if found is None:
        return Verdict.BLOCK, NO_VERDICT  # Unreadable must never count as passing.
    return Verdict(found[1].upper()), "verdict given by the reviewing model"
