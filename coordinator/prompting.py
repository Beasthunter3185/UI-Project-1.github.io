"""Prompt building and verdict parsing, shared by local workers and the cloud runner."""

import re

from .models import Verdict

_REVIEW_PROMPT = "\n\nEnd with one line: VERDICT: PASS, WARN, FAIL or BLOCK."
_VERDICT_LINE = re.compile(r"[*_ ]*VERDICT\s*:\s*(PASS|WARN|FAIL|BLOCK)[*_. ]*", re.I)


def build_prompt(prompt: str, critique: str | None, review: bool, work: str) -> str:
    if critique:
        prompt += "\n\nA reviewer rejected the previous answer. Address this:\n" + critique
    if work:
        prompt += "\n\nWork to review:\n" + work
    return prompt + (_REVIEW_PROMPT if review else "")


def judge(response: str, review: bool) -> tuple[Verdict, str]:
    """An empty answer fails. A review takes the verdict from its last line."""
    if not response.strip():
        return Verdict.FAIL, "model returned an empty response"
    if not review:
        return Verdict.PASS, ""
    found = _VERDICT_LINE.fullmatch(response.strip().splitlines()[-1].strip())
    if found is None:
        return Verdict.WARN, "review gave no verdict line"
    return Verdict(found[1].upper()), "verdict given by the reviewing model"
