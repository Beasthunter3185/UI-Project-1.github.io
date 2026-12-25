"""Token usage of one model call: parsing backend responses and the rolling tokens/sec.

Pure, and shared with the worker. Counts a backend does not report stay None; nothing here
estimates a number. Formula: docs/orbital/orbital-spec.md, "Tokens/sec".
"""

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import WorkerNodeId

WINDOW_SECONDS = 30.0
MAX_TOKENS = 100_000_000
MAX_DURATION = 86_400.0


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int | None = Field(default=None, ge=0, le=MAX_TOKENS)
    output_tokens: int | None = Field(default=None, ge=0, le=MAX_TOKENS)
    duration_seconds: float | None = Field(default=None, ge=0, le=MAX_DURATION,
                                           allow_inf_nan=False)
    # backend: generation time the backend measured. wall: the whole HTTP request.
    duration_source: Literal["backend", "wall"] | None = None
    # Reading the prompt, if the backend timed it. Never part of duration_seconds or a rate.
    prompt_seconds: float | None = Field(default=None, ge=0, le=MAX_DURATION,
                                         allow_inf_nan=False)


class UsageReport(Usage):
    """Worker request body. Backend, provider and time are filled in by the coordinator."""

    node_id: WorkerNodeId
    lease_id: str


class Completion(str):
    """The answer text, plus what it cost if the backend said so."""

    usage: Usage | None
    truncated: bool  # The backend stopped at its output limit, so the text may be cut off.
    # What a model produced besides text. Only the worker's repo tasks look at these.
    thinking: str = ""
    calls: tuple[dict, ...] = ()  # [{"name", "arguments"}]: tools it tried to call.

    def __new__(cls, text: str, usage: Usage | None = None, truncated: bool = False):
        self = super().__new__(cls, text)
        self.usage, self.truncated = usage, truncated
        return self


def _count(source: Any, key: str) -> int | None:
    value = source.get(key) if isinstance(source, dict) else None
    # bool is an int in Python, but never a token count.
    valid = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TOKENS
    return value if valid else None


def _usage(input_tokens, output_tokens, duration, source) -> Usage | None:
    if input_tokens is None and output_tokens is None:
        return None
    if duration is None or not 0 < duration <= MAX_DURATION:
        duration = source = None
    return Usage(input_tokens=input_tokens, output_tokens=output_tokens,
                 duration_seconds=duration, duration_source=source)


def _seconds(chunk: Any, key: str) -> float | None:
    """A positive duration Ollama reported in nanoseconds, else None."""
    nanos = chunk.get(key) if isinstance(chunk, dict) else None
    known = isinstance(nanos, int) and not isinstance(nanos, bool)
    return nanos / 1e9 if known and 0 < nanos <= MAX_DURATION * 1e9 else None


def from_ollama(chunk: dict, elapsed: float | None = None) -> Usage | None:
    """The final (done) stream chunk. eval_duration covers generation only.

    Without it, `elapsed` (the whole request, on the worker's clock) is used and marked "wall".
    """
    generating = _seconds(chunk, "eval_duration")
    found = _usage(_count(chunk, "prompt_eval_count"), _count(chunk, "eval_count"),
                   generating or elapsed, "backend" if generating else "wall")
    if found is not None:
        found.prompt_seconds = _seconds(chunk, "prompt_eval_duration")
    return found


def from_cloud(kind: str, data: Any, elapsed: float) -> Usage | None:
    """These APIs report no duration, so `elapsed` is the request's wall time."""
    body = data if isinstance(data, dict) else {}
    if kind == "gemini":
        meta = body.get("usageMetadata")
        output = _count(meta, "candidatesTokenCount")
        thoughts = _count(meta, "thoughtsTokenCount")  # Generated too, but counted apart.
        if thoughts is not None:
            output = (output or 0) + thoughts
        return _usage(_count(meta, "promptTokenCount"), output, elapsed, "wall")
    usage = body.get("usage")
    return _usage(_count(usage, "prompt_tokens"), _count(usage, "completion_tokens"),
                  elapsed, "wall")


def rolling_tps(samples: Iterable[tuple[float, float | None, int | None]], now: float,
                window: float = WINDOW_SECONDS) -> float | None:
    """Tokens/sec over the window from (finished_at, duration, output_tokens) samples.

    Each call's tokens are spread evenly over its duration; only the part inside the window
    counts. None when no measurable sample falls in the window; 0.0 only if one did and
    produced no tokens.
    """
    total, seen = 0.0, False
    for finished, duration, tokens in samples:
        if tokens is None or not duration:
            continue
        overlap = min(finished, now) - max(finished - duration, now - window)
        if overlap > 0:
            seen = True
            total += tokens * overlap / duration
    return total / window if seen else None
