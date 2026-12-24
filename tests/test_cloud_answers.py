"""What the coordinator makes of a cloud model's answer: verdicts, cut-offs, hidden errors."""
import asyncio

import httpx
import pytest
from test_cloud_routing import KEY, add, env, get, provider, run, step  # noqa: F401

from coordinator import model_catalog, provider_client
from coordinator.prompting import judge


@pytest.mark.parametrize("last, verdict", [
    ("VERDICT: PASS", "PASS"), ("**Verdict:** WARN.", "WARN"), ("FAIL", "FAIL"),
    ("**VERDICT: FAIL**", "FAIL"), ("## Verdict: BLOCK", "BLOCK"), ("`VERDICT: FAIL`", "FAIL"),
    ("It is more robust. VERDICT: PASS", "PASS")])
def test_decorated_verdicts_count(last, verdict):
    assert judge(f"Some findings.\n{last}\n", True) == (
        verdict, "verdict given by the reviewing model")


@pytest.mark.parametrize("last", [
    "VERDICT: PASS, WARN, FAIL or BLOCK.", "VERDICT: not PASS", "It should not PASS",
    "Verdict: FAILURE", "It could pass", "VERDICT:"])
def test_other_text_is_no_verdict(last):
    assert judge(last, True) == ("BLOCK", "review gave no verdict line")


def test_long_decoration_is_parsed_quickly():
    import time
    started = time.perf_counter()
    judge("*" * 20_000 + "x", True), judge("VERDICT " * 5_000, True)
    assert time.perf_counter() - started < 1


def test_a_cut_off_review_does_not_pass():
    assert judge("The code has a bug in", True, True) == (
        "FAIL", "review was cut off before its verdict")
    assert judge("Bad.\nVERDICT: FAIL", True, True)[0] == "FAIL"
    assert judge("def f():", False, True) == ("WARN", "answer was cut off at the output limit")
    assert judge("", False, True) == ("FAIL", "model used its whole output limit before answering")


def ask(kind, reply):
    seen = []

    def handler(request):
        seen.append(request)
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    row = {"kind": kind, "base_url": "https://x"}
    return asyncio.run(provider_client.complete(row, "m", "p", KEY, httpx.MockTransport(handler))), seen


def test_finish_reasons_mark_a_cut_off_answer():
    gemini = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [
        {"text": "secret reasoning", "thought": True}, {"text": "half an ans"}]}}]}
    text, _ = ask("gemini", gemini)
    assert (text, text.truncated) == ("half an ans", True)
    message = {"message": {"content": None}, "finish_reason": "length"}
    text, _ = ask("openrouter", {"choices": [message]})
    assert (text, text.truncated) == ("", True)
    text, _ = ask("groq", {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    assert (text, text.truncated) == ("ok", False)


def test_output_limits_leave_room_for_reasoning_but_fit_groqs_free_tier():
    import json
    answer = {"choices": [{"message": {"content": "x"}}]}
    limits = {kind: json.loads(ask(kind, answer)[1][0].content)["max_tokens"]
              for kind in ("groq", "openrouter", "openai_compat")}
    assert limits == {"groq": 4096, "openrouter": 8192, "openai_compat": 4096}


@pytest.mark.parametrize("body", [
    {"error": {"code": 429, "message": f"slow down {KEY}"}},
    {"choices": [{"error": {"code": 429, "message": "busy"}, "message": {"content": ""}}]}])
def test_a_429_inside_a_200_pauses_the_provider(body):
    with pytest.raises(provider_client.ProviderRateLimited) as caught:
        ask("openrouter", body)
    assert KEY not in str(caught.value)


def test_other_errors_inside_a_200(monkeypatch):
    monkeypatch.setattr(provider_client, "BACKOFF_SECONDS", 0)
    with pytest.raises(provider_client.ProviderUnavailable, match="502"):
        ask("openrouter", {"error": {"code": 502, "message": "upstream"}})
    with pytest.raises(provider_client.ProviderUnavailable, match="502"):
        ask("openrouter", {"error": "no code"})
    with pytest.raises(provider_client.ProviderRejected, match="no such model"):
        ask("openrouter", {"error": {"code": 404, "message": "no such model"}})
    with pytest.raises(provider_client.ProviderUnavailable, match="408"):
        ask("openrouter", httpx.Response(408))


def test_a_cut_off_review_is_tried_again_instead_of_completing_the_run(env):
    app, client, cloud = env
    run_id = run(client, provider_id=provider(client), max_retries=1)["run_id"]
    parent = add(client, run_id).json()["task_id"]
    review = add(client, run_id, parent_task_id=parent,
                 payload={"prompt": "check", "review": True}).json()["task_id"]
    cut = {"choices": [{"message": {"content": "It breaks when"}, "finish_reason": "length"}]}
    replies = ["draft", cut, "Fine.\nVERDICT: PASS"]

    def handler(request):
        item = replies.pop(0)
        return httpx.Response(200, json=item if isinstance(item, dict) else {
            "choices": [{"message": {"content": item}}]})

    app.state.provider_transport = httpx.MockTransport(handler)
    step(app), step(app)
    assert get(client, f"/tasks/{review}")["status"] == "queued"  # Before: done with WARN.
    step(app)
    assert get(client, f"/tasks/{review}")["verdict"] == "PASS"
    assert get(client, f"/tasks/{parent}")["attempt"] == 1  # The developer was not blamed.


def test_catalog_leaves_out_models_that_cannot_answer_a_text_prompt():
    names = ["gemini-3-flash-preview", "gemini-2.5-flash-image", "deep-research-preview-04-2026",
             "antigravity-preview-latest", "gemini-2.5-computer-use-preview-10-2025"]
    body = {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                       for n in names]}
    row = {"kind": "gemini", "base_url": "https://x"}
    found = model_catalog.fetch(row, KEY, httpx.MockTransport(
        lambda r: httpx.Response(200, json=body)))
    assert found == ["gemini-3-flash-preview"]
