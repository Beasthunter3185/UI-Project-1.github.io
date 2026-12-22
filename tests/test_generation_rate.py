"""Generation-only speed from Ollama's own timing, and the honest fallback to the whole request."""
import asyncio
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from test_swarm_loop import FakeRunner, add_task, enable, work
from test_usage import node, rows

from coordinator import migrate
from coordinator.db import Database
from coordinator.usage import Completion, Usage, from_ollama
from worker_node.client import CoordinatorClient
from worker_node.runner import OllamaRunner

STAGE = Path(__file__).parents[1] / "dashboard" / "stage.js"
FULL = {"prompt_eval_count": 500, "prompt_eval_duration": 8 * 10**9, "eval_count": 60, "eval_duration": 2 * 10**9}


def test_prompt_time_is_kept_apart_and_wall_time_is_only_a_fallback():
    got = from_ollama(FULL, elapsed=99)
    assert (got.duration_seconds, got.duration_source, got.prompt_seconds) == (2.0, "backend", 8.0)
    for missing in ({}, {"eval_duration": 0}, {"eval_duration": "x"}, {"eval_duration": True}):
        got = from_ollama({"eval_count": 60, **missing}, elapsed=5)
        assert (got.duration_seconds, got.duration_source, got.prompt_seconds) == (5, "wall", None)
    assert from_ollama({"done": True}, elapsed=5) is None  # No counts: nothing to report.


def generate(tail):
    lines = [{"response": "hey"}, {"response": "", "done": True, **tail}]
    reply = httpx.MockTransport(lambda _: httpx.Response(200, text="\n".join(map(json.dumps, lines))))

    async def go():
        runner = OllamaRunner("http://ollama")
        await runner.aclose()
        runner._http = httpx.AsyncClient(transport=reply, base_url="http://ollama")
        return await runner.generate("p", "m", lambda: None)

    return asyncio.run(go())


def test_the_runner_times_the_request_itself_and_sees_a_cut_off_answer():
    assert generate(FULL).usage.duration_source == "backend"
    assert generate({"eval_count": 3}).usage.duration_source == "wall"
    assert generate({}).usage is None
    assert generate({"done_reason": "length"}).truncated and not generate({"done_reason": "stop"}).truncated


@pytest.mark.parametrize("usage, kind, speed, rolling", [
    (Usage(output_tokens=60, duration_seconds=2, duration_source="backend", prompt_seconds=8), "generation", 30, 2),
    (Usage(output_tokens=60, duration_seconds=10, duration_source="wall"), "request", None, 2),
    (Usage(input_tokens=5), None, None, None),
    (Usage(output_tokens=0, duration_seconds=1, duration_source="backend"), "generation", 0, 0)])
def test_what_the_node_shows(client, app, tmp_path, usage, kind, speed, rolling):
    enable(client)
    add_task(client)
    work(app, tmp_path, runner=FakeRunner(Completion("answer", usage)))
    shown, last = node(client)["tokens_per_sec"], node(client)["last_usage"]
    assert (last["timing_kind"], last["generation_tps"], last["prompt_seconds"]) \
        == (kind, speed, usage.prompt_seconds)
    assert shown is None if rolling is None else shown == pytest.approx(rolling, abs=0.05)


def test_unknown_values_are_left_out_of_the_request():
    sent = []

    async def go():
        api = CoordinatorClient("http://test", "t", "pc")
        await api.aclose()
        api._http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
            lambda r: sent.append(json.loads(r.content)) or httpx.Response(204)))
        await api.report_usage("t", "l", Usage(output_tokens=5))

    asyncio.run(go())
    assert sent == [{"node_id": "pc", "lease_id": "l", "output_tokens": 5}]


def test_the_dashboard_text():
    code = f"""const S = require({json.dumps(str(STAGE))});
    const u = {{output_tokens: 60, duration_seconds: 2, duration_source: "backend", generation_tps: 30}};
    console.log([S.usageText(u), S.usageText({{...u, duration_source: "wall", generation_tps: null}}),
                 S.rateText(null)].join("\\n"));"""
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout.splitlines()
    assert out == ["last call 60 tokens in 2.0 s (generation time), 30 tok/s while generating",
                   "last call 60 tokens in 2.0 s (whole request, including network)", "tok/s n/a"]


NEW = {"tasks": ["allowed_files"], "token_usage": ["prompt_seconds"],
       "schematic_messages": ["task_id", "node_id", "fallbacks"]}


def test_a_v15_database_gains_the_columns_and_keeps_its_rows(client, app, tmp_path):
    path = tmp_path / "v15.db"
    with Database(path).transaction() as conn:
        conn.execute("INSERT INTO tasks (task_id, topic, payload, stage, status, created_at) "
                     "VALUES ('t', 't', '{}', 'FAN_OUT', 'queued', 1)")
        conn.execute("INSERT INTO schematic_sessions (session_id, title, created_at, updated_at) VALUES ('s', 't', 1, 1)")
        conn.execute("INSERT INTO schematic_messages (session_id, role, content, created_at) VALUES ('s', 'user', 'hi', 1)")
        for table, names in NEW.items():
            for name in names:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
        conn.execute("PRAGMA user_version = 15")
    for _ in range(2):  # Repeating it is harmless.
        with Database(path).transaction() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == migrate.SCHEMA_VERSION == 18
            assert conn.execute("SELECT allowed_files FROM tasks").fetchone()[0] is None  # Still unrestricted.
            row = conn.execute("SELECT * FROM schematic_messages").fetchone()
            assert (row["content"], row["fallbacks"], row["task_id"]) == ("hi", "[]", None)
