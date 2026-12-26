"""The run story: why a run stopped, in words, and the real number of attempts."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

STORY = r"""
const assert = require("assert"), S = require("./dashboard/story.js");
const task = (o) => ({ task_id: "d1", role: "developer", status: "failed", failures: 3, payload: {}, ...o });
const run = (tasks, stage = "BLOCKED") => ({ stage, tasks });
const gate = (output, attempt = 3, status = "failed") => ({ task_id: "d1", attempt, check_name: "pytest", status, output });
const OUT = "FAILED tests/test_checkout.py::test_total - assert 27.0 == 16.2\nFAILED tests/test_order.py::test_new - boom\n";

// Attempts: three rejected tries are three, not one; a passing one counts too.
assert.equal(S.attempts(task({})), 3);
assert.equal(S.attempts(task({ status: "done", failures: 1 })), 2);
assert.equal(S.attempts(task({ status: "leased", failures: 0 })), 1);
assert.equal(S.attempts(task({ status: "queued", failures: 0 })), 0);
assert.equal(S.attempts(task({ status: "queued", failures: 2 })), 2);

// Names come out once each, in order, from pytest's own summary lines only.
assert.deepEqual(S.names(OUT + OUT + "ERROR tests/x.py - ImportError"), ["tests/test_checkout.py::test_total", "tests/test_order.py::test_new", "tests/x.py"]);
assert.deepEqual(S.names("no failures here"), []);

// Not blocked: no story.
assert.equal(S.reason(run([task({})], "RUN"), [], []), null);

// Only tests that already failed before the change: not the change's fault.
const before = [{ id: "tests:pytest", level: "warn", names: ["tests/test_checkout.py::test_total"] }];
let why = S.reason(run([task({})]), [gate("FAILED tests/test_checkout.py::test_total - x")], before);
assert.equal(why.tone, "warn"); assert.match(why.text, /already failed before any agent changed anything/);
assert.match(why.next, /Remove this run/);

// A new failure next to an old one: the change broke something.
why = S.reason(run([task({})]), [gate(OUT)], before);
assert.equal(why.tone, "fail"); assert.match(why.text, /made 2 tests fail/);

// An answer the worker refused.
why = S.reason(run([task({ payload: { critique: "your change was not applied: tests/test_checkout.py is an existing test and may not be changed" } })]), [], []);
assert.match(why.text, /refused: tests\/test_checkout.py is an existing test/);

// GitHub drift adds one sentence.
const drift = [{ id: "github", level: "warn", names: [] }];
assert.match(S.reason(run([task({})]), [gate("FAILED a::b")], drift).next, /git pull/);
assert.doesNotMatch(S.reason(run([task({})]), [gate("FAILED a::b")], []).next, /git pull/);

// Nothing known: still a sentence and a next step. Reviews are not mistaken for the developer.
why = S.reason(run([task({ role: "tester", payload: { review: true } }), task({})]), [], []);
assert.match(why.text, /failed after its retries/); assert.match(why.next, /Unblock or Remove/);
assert.deepEqual(S.rows([{ level: "warn", title: "t", detail: "d" }]), [{ level: "warn", label: "heads-up", text: "t", detail: "d" }]);
"""


def test_the_story_and_the_attempt_count():
    done = subprocess.run(["node", "-e", STORY], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
