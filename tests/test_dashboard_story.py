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

// Rejected by reviewers until the retries ran out: the last review's problems, not its optional ideas.
const rejected = task({ payload: { critique: "Use chunks.\n\n### Problems\n1. `_` counts as a word.\n\nVERDICT: FAIL" } });
const tester = { task_id: "t2", role: "tester", status: "failed", verdict: "FAIL", parent_task_id: "d1", payload: { review: true } };
why = S.reason(run([rejected, tester]), [], []);
assert.equal(why.text, "The reviewers rejected the work 3 time(s) and the retries are used up. The last review said: 1. `_` counts as a word.");
assert.match(why.next, /clearer goal/);
assert.equal(S.problem("A\nPROBLEMS:\n1. x\n2. y\nVERDICT: FAIL"), "1. x 2. y");

// A reviewer's BLOCK is explained as one, with the way out that really applies.
const review = { task_id: "t1", role: "contrarian", status: "failed", verdict: "BLOCK", payload: { review: true } };
const done = task({ status: "done", verdict: "PASS" });
const held = { ...run([done, review]), blocked_reviews: [{ task_id: "t1", attempt: 1, role: "contrarian", part: "main", problem: "a guess" }] };
why = S.reason(held, [], []);
assert.match(why.text, /contrarian blocked the work: a guess/); assert.match(why.next, /accept the work anyway/);
why = S.reason({ ...held, blocked_reviews: [] }, [], []);
assert.match(why.text, /without a usable verdict/); assert.doesNotMatch(why.next, /accept/);

const A = require("./dashboard/accept-review.js"), P = require("./dashboard/approvals.js");
const item = { action_id: "a", trigger: "review_blocked", run_id: "r/1", ref: "t1", detail: "x" };
assert.equal(P.itemModel(item, held).review.attempt, 1);
assert.equal(P.itemModel(item, held).canDismiss, true);
assert.equal(P.itemModel(item, { blocked_reviews: [] }).review, null);
assert.equal(P.itemModel(item, null).review, null);   // The run could not be read: no button.
assert.deepEqual(A.request("r/1", held.blocked_reviews[0], " it is right "),
  { path: "/runs/r%2F1/accept-review", body: { task_id: "t1", attempt: 1, reason: "it is right" } });
assert.notEqual(A.missing("   short   "), ""); assert.equal(A.missing("long enough"), "");
assert.equal(A.problem(new Error('409: {"detail":"run is not blocked"}')), "run is not blocked");
assert.match(A.problem(new Error('404: {"detail":"Not Found"}')), /needs an update/);
const over = { accepted_reviews: [{ task_id: "t1", attempt: 1, reason: "r" }] }, was = { ...review, status: "done", attempt: 1 };
assert.equal(A.acceptedFor(over, was).reason, "r");
assert.equal(A.acceptedFor(over, { ...was, attempt: 2 }), null);
assert.equal(A.acceptedFor(over, { ...was, status: "queued" }), null);

const M = require("./dashboard/map-model.js");
const cloud = (t) => M.build({ nodes: [], run: { run_id: "r", tasks: [{ ...t, provider_id: "p" }] } }, []).finished.size;
assert.equal(cloud(was), 0); assert.equal(cloud({ ...was, verdict: "PASS" }), 1);
assert.deepEqual(S.rows([{ level: "warn", title: "t", detail: "d" }]), [{ level: "warn", label: "heads-up", text: "t", detail: "d" }]);
"""


def test_the_story_and_the_attempt_count():
    done = subprocess.run(["node", "-e", STORY], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
