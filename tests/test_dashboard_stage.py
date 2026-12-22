"""The dashboard's live Stage: API replies to mapper input, the run bar and provider saves."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

STAGE = r"""
const assert = require("assert"), S = require("./dashboard/stage.js"), G = require("./docs/orbital/orbital-geometry.js");
const node = (o) => ({ node_id: "pc", online: true, compute_enabled: true, vram_mb: 12000, ...o });
const run = { run_id: "r1", stage: "RUN", status: "running", tasks: [
  { task_id: "t1", status: "leased", claimed_by: "pc", claimed_at: 1, payload: { sub_loop_id: "api" } },
  { task_id: "t2", status: "leased", claimed_by: "coordinator-cloud", provider_id: "or", claimed_at: 2, payload: { sub_loop_id: "docs" } }] };
const or = { provider_id: "or", label: "OR", kind: "openrouter", enabled: true, free_only: true };
const legacy = { provider_id: "old", label: "Legacy", kind: "openrouter", enabled: false, tokens_per_sec: 99 };
const scene = (nodes, providers, extra = {}, now = 1000) =>
  G.mapState(S.stageInput({ nodes, run, limits: null, items: [], schema: null, ...extra }, providers, now), { width: 390, height: 540 });
const sat = (s, id) => s.satellites.find((x) => x.id === id);

// Null, missing and zero are three different things; only a number moves the orb.
for (const value of [null, undefined]) {
  const s = sat(scene([node({ tokens_per_sec: value })], []), "pc");
  assert.equal(s.tps, null); assert.match(s.text, /tok\/s n\/a/); assert.equal(s.loops[0].omega, 0);
  assert.equal(S.rateText(value), "tok/s n/a");
}
let s = sat(scene([node({ tokens_per_sec: 42 })], []), "pc");
assert.match(s.text, /42 tok\/s/); assert(s.loops[0].omega > 0);
assert.equal(S.rateText(0), "0.0 tok/s"); assert.equal(S.rateText(42.4), "42 tok/s");
s = scene([node({})], [{ ...or, tokens_per_sec: 8 }, legacy]);
assert.match(sat(s, "or").text, /8\.0 tok\/s/); assert(!sat(s, "old"), "a disabled provider is not drawn");

// Cooldown seconds come from the coordinator's clock, whatever the browser's says.
const limits = { now: 5000, pools: {}, providers: [{ provider_id: "or", rpm: 20, requests_in_window: 1, cooldown_until: 5042, consecutive_429: 1 }] };
assert.equal(S.coordinatorNow(limits, 2, 99999), 5002);
assert.equal(S.coordinatorNow({ pools: {} }, 2, 77), 77); assert.equal(S.coordinatorNow(null, 2, 77), 77);
assert.match(sat(scene([], [or], { limits }, S.coordinatorNow(limits, 2, 99999)), "or").text, /429, 40 s left/);

// The timing kind is always named, and unknown parts are said to be unknown.
const usage = { output_tokens: 60, duration_seconds: 2, duration_source: "backend" };
assert.equal(S.usageText(usage), "last call 60 tokens in 2.0 s (generation time)");
assert.match(S.usageText({ ...usage, duration_source: "wall" }), /whole request, including network/);
assert.equal(S.usageText({ ...usage, output_tokens: null, duration_seconds: null }), "last call unknown tokens, time not reported");
assert.equal(S.usageText(null), "no calls measured");

// Newest unfinished run, else newest; a pinned run always wins.
const runs = [{ run_id: "c", status: "completed" }, { run_id: "b", status: "needs_review" }, { run_id: "a", status: "running" }];
assert.equal(S.chooseRun(runs, null), "b"); assert.equal(S.chooseRun(runs, "a"), "a");
assert.equal(S.chooseRun(runs.slice(0, 1), null), "c"); assert.equal(S.chooseRun([], null), null);

// Gate and an empty system.
const items = [{ trigger: "schema_needs_approval", status: "open", run_id: "r1" }];
assert.equal(scene([], [], { items, run: { ...run, stage: "FAN_OUT", status: "open", tasks: [] } }).hub.state, "GATED");
assert.equal(scene([], [], { run: null }).hub.state, "IDLE");
"""

BAR = r"""
const assert = require("assert"), { barModel, unblockRequest } = require("./dashboard/shell.js");
const { savePlan, enableWarning } = require("./dashboard/providers.js");
const nodes = [{ node_id: "pc", compute_enabled: true }, { node_id: "off", compute_enabled: false }];
const run = { run_id: "r/1", topic: "T", stage: "RUN" };
let m = barModel(run, "RUNNING", nodes);
assert.deepEqual([m.state, m.unblock, m.stop], ["RUNNING, RUN", false, ["pc"]]);
for (const state of ["GATED", "IDLE", "RUNNING"]) assert(!barModel(run, state, nodes).unblock);
m = barModel({ ...run, stage: "BLOCKED" }, "BLOCKED", nodes.slice(1));
assert.deepEqual([m.state, m.unblock, m.stop], ["BLOCKED", true, []]);
assert.deepEqual([barModel(null, "GATED", []).state, barModel(null, "IDLE", []).unblock], ["IDLE", false]);
const u = unblockRequest("r/1");
assert.equal(u.path, "/runs/r%2F1/unblock"); assert.equal(JSON.stringify(u.body), "{}");

// Saving never sends `enabled`, so a disabled legacy row stays disabled.
const form = { label: "L", kind: "openrouter", url: "https://x/v1", model: "openrouter/free", key: "k", free: true };
const legacy = { provider_id: "old", label: "Legacy", kind: "openrouter", enabled: false, free_only: false, created_at: 1 };
const current = { provider_id: "new", label: "Main", kind: "openrouter", enabled: true, free_only: true, created_at: 2 };
for (const existing of [undefined, legacy, current]) assert(!JSON.stringify(savePlan(form, existing)).includes("enabled"));
assert.deepEqual(savePlan(form, undefined)[0].body, { label: "L", kind: "openrouter", default_model: "openrouter/free", base_url: "https://x/v1", free_only: true });
assert.deepEqual(savePlan(form, legacy)[0], { method: "PATCH", path: "/{id}", body: { free_only: true, default_model: "openrouter/free" } });
assert.deepEqual(savePlan(form, current).map((s) => s.method), ["PUT"]);
assert(!("free_only" in savePlan({ ...form, kind: "groq" }, undefined)[0].body));  // The server refuses it there.
assert(!("base_url" in savePlan({ ...form, key: "" }, current)[0].body));
assert.match(enableWarning(legacy, [legacy, current]), /older than "Main".*not limited to free/);
assert.equal(enableWarning(current, [legacy, current]), "");
"""


@pytest.mark.parametrize("script", [STAGE, BAR], ids=["stage", "bar-and-providers"])
def test_pure_logic(script):
    done = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr


def test_every_script_parses_and_stays_small():
    files = [*DASHBOARD.glob("*.js"), *(ROOT / "docs" / "orbital").glob("*.js")]
    for path in files:
        done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
    for path in [*files, *DASHBOARD.glob("*.css"), DASHBOARD / "index.html", DASHBOARD / "server.py"]:
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 250, path.name


def test_page_has_no_inline_script_or_html_injection():
    html = (DASHBOARD / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and "05e97c20" not in html
    for path in DASHBOARD.glob("*.js"):
        assert not re.search(r"\.innerHTML\s*=|insertAdjacentHTML|document\.write", path.read_text(encoding="utf-8")), path.name


def test_css_colours_match_the_renderer():
    css = (DASHBOARD / "dashboard.css").read_text(encoding="utf-8")
    tokens = (ROOT / "docs" / "orbital" / "orbital-render.js").read_text(encoding="utf-8")
    root = dict(re.findall(r"--(\w+):(#\w{6})", css))
    named = {"gated": "GATED"}
    for name, value in root.items():
        assert re.search(rf'\b{named.get(name, name)}: "{value}"', tokens), name
    assert len(root) == 10
