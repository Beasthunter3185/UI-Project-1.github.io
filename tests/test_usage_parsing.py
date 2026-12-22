"""Token usage parsing and the 30 s rolling rate. No app or database."""
import asyncio
import json

import httpx
import pytest

from coordinator.usage import from_cloud, from_ollama, rolling_tps
from worker_node.runner import OllamaRunner


# --- parsing ---------------------------------------------------------------

@pytest.mark.parametrize("chunk,expected", [
    ({"prompt_eval_count": 5, "eval_count": 40, "eval_duration": 2_000_000_000}, (5, 40, 2.0)),
    ({"eval_count": 40, "eval_duration": 10**9}, (None, 40, 1.0)),       # Cached prompt.
    ({"prompt_eval_count": 5, "eval_count": 0, "eval_duration": 10**6}, (5, 0, 0.001)),
    ({"eval_count": 40}, (None, 40, None)),
    ({"eval_count": 40, "eval_duration": 0}, (None, 40, None)),
    ({"prompt_eval_count": 5, "eval_count": -1, "eval_duration": "x"}, (5, None, None)),
    ({"eval_count": True, "eval_duration": 10**9}, None),
    ({"done": True}, None), ({}, None)])
def test_ollama_usage(chunk, expected):
    got = from_ollama(chunk)
    assert (got and (got.input_tokens, got.output_tokens, got.duration_seconds)) == expected
    assert got is None or got.duration_source == ("backend" if got.duration_seconds else None)


@pytest.mark.parametrize("kind,data,expected", [
    ("openrouter", {"usage": {"prompt_tokens": 9, "completion_tokens": 30}}, (9, 30)),
    ("groq", {"usage": {"prompt_tokens": 9, "completion_tokens": 0}}, (9, 0)),
    ("groq", {"usage": {"prompt_tokens": 9}}, (9, None)),
    ("groq", {"usage": {"prompt_tokens": "9", "completion_tokens": 3.5}}, None),
    ("groq", {"usage": None}, None), ("groq", {}, None), ("groq", [], None),
    ("gemini", {"usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 10}}, (4, 10)),
    ("gemini", {"usageMetadata": {"candidatesTokenCount": 10, "thoughtsTokenCount": 5}}, (None, 15)),
    ("gemini", {"usageMetadata": []}, None)])
def test_cloud_usage(kind, data, expected):
    got = from_cloud(kind, data, 1.5)
    assert (got and (got.input_tokens, got.output_tokens)) == expected
    assert got is None or (got.duration_seconds, got.duration_source) == (1.5, "wall")


@pytest.mark.parametrize("tail", [{"eval_count": 3, "eval_duration": 10**9}, {}])
def test_ollama_runner_keeps_the_final_counts(tail):
    lines = [{"response": "he"}, {"response": "y", "done": True, **tail}]
    reply = httpx.MockTransport(
        lambda _: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines)))

    async def go():
        runner = OllamaRunner("http://ollama")
        await runner.aclose()
        runner._http = httpx.AsyncClient(transport=reply, base_url="http://ollama")
        return await runner.generate("p", "m", lambda: None)

    text = asyncio.run(go())
    assert text == "hey" and (text.usage and text.usage.output_tokens) == tail.get("eval_count")


# --- the rate --------------------------------------------------------------

@pytest.mark.parametrize("samples,expected", [
    ([], None),
    ([(100, 10, 300)], 10.0),
    ([(80, 20, 200)], 100 / 30),               # Half of the call is inside the window.
    ([(100, 60, 600)], 10.0),                  # Longer than the window.
    ([(100, 10, 300), (95, 5, 150)], 15.0),    # Overlapping calls add up.
    ([(70, 10, 300)], None), ([(10, 5, 300)], None),   # Expired, exactly and long ago.
    ([(100, 10, 0)], 0.0),                     # Measured, and it produced nothing.
    ([(100, None, 300)], None), ([(100, 10, None)], None), ([(100, 0, 300)], None)])
def test_rolling_rate(samples, expected):
    got = rolling_tps(samples, now=100)
    assert got is None if expected is None else got == pytest.approx(expected)
