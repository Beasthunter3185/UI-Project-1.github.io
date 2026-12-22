"""The Stage's motion layer: drift, camera, chains, particles and the inspector's text."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

SETUP = r"""
const assert = require("assert"), G = require("./docs/orbital/orbital-geometry.js"), M = require("./docs/orbital/orbital-motion.js");
const K = require("./docs/orbital/orbital-chain.js"), R = require("./docs/orbital/orbital-render.js"), S = require("./dashboard/stage.js");
const DT = 1 / 30, ids = (n) => Array.from({ length: n }, (_, i) => "n" + i);
// n working nodes, each holding one sub-loop.
const scene = (n, tps, o = {}, theta = {}, view = {}) => G.mapState({ now: 1000, limits: null, actionItems: [], schema: null, providers: [],
  nodes: ids(n).map((id) => ({ node_id: id, online: true, compute_enabled: true, vram_mb: 12000, ...o })),
  run: { run_id: "r", stage: "RUN", status: "running", tasks: o.idle ? [] : ids(n).map((id) => ({ task_id: "t" + id, status: "leased", claimed_by: id, payload: { sub_loop_id: "l" + id } })) },
  tps: Object.fromEntries(ids(n).map((id) => [id, tps])) }, { width: 390, height: 540, clock: { flow: 0, theta }, ...view });
const play = (make, frames, opts = {}, st = M.initial(), each) => {
  for (let i = 0; i < frames; i++) { const s = make(st.theta); st = M.step(st, s, { dt: DT, ...opts }); if (each) each(st, s); }
  return st;
};
const prims = (s, st, o) => JSON.stringify(R.primitives(M.pose(s, st, o)));
"""

MOTION = SETUP + r"""
// Drift never passes 3 px, and really moves.
let most = 0;
for (let i = 0; i < 8; i++) for (let t = 0; t < 600; t += 0.1) { const d = M.drift(i, t); most = Math.max(most, Math.hypot(d.x, d.y)); }
assert(most <= 3 && most > 1.5, String(most));

// Still (reduced motion): the same picture the mapper draws on its own.
for (const make of [() => scene(3, 40), () => scene(3, null, { online: false })]) {
  const s = make(), st = M.step(M.initial(), s, { still: true, dt: 5 }), p = M.pose(s, st);
  s.satellites.forEach((a, i) => { for (const k of ["x", "y", "r"]) assert(Math.abs(a[k] - p.satellites[i][k]) < 1e-9);
    for (const k of ["x", "y"]) assert(Math.abs(a.caption[k] - p.satellites[i].caption[k]) < 1e-9); });
  s.links.forEach((l, i) => l.beads.forEach((b, j) => assert(Math.hypot(b.x - p.links[i].beads[j].x, b.y - p.links[i].beads[j].y) < 1e-9)));
  assert(p.satellites.every((x) => !x.swarm.length));
  assert.equal(prims(s, st), prims(s, M.step(st, s, { still: true, dt: 5 })));
  assert.equal(M.step(st, s, { still: true, focus: "n1" }).cam.zoom, M.target(s, "n1").zoom);  // Focus is a cut.
}

// Camera: settles exactly, no overshoot from rest, any dt.
const s = scene(4, 40), goal = M.target(s, "n1", { bottom: 180 });
let cam = { ...M.target(s, null), v: {} }, zoom = cam.zoom;
for (let i = 0; i < 90; i++) { cam = M.springTo(cam, goal, DT); assert(cam.zoom >= zoom - 1e-9 && cam.zoom <= goal.zoom + 1e-9); zoom = cam.zoom; }
assert.deepEqual([cam.x, cam.y, cam.zoom], [goal.x, goal.y, goal.zoom]);
assert(Number.isFinite(M.springTo({ x: 0, y: 0, zoom: 1 }, goal, 60).x));
// The focused orb, its orbit and caption land in the part the inspector leaves free.
for (const [W, H, panel] of [[320, 420, { bottom: 170 }], [390, 557, { bottom: 170 }], [1120, 620, { right: 304 }]]) for (const n of [1, 3, 8]) {
  const sc = scene(n, 40, {}, {}, { width: W, height: H });
  for (const id of ids(n)) {
    const p = M.pose(sc, M.step(M.initial(), sc, { still: true, focus: id, panel })).satellites.find((x) => x.id === id);
    assert(p.x - p.ex >= 0 && p.x + p.ex <= W - (panel.right || 0), `${W} ${n} ${id} x`);
    assert(Math.min(p.y - p.ey, p.caption.y - 10) >= -1 && Math.max(p.y + p.ey, p.caption.above ? 0 : p.caption.y + 28) <= H - (panel.bottom || 0) + 1, `${W} ${n} ${id} y`);
  }
}

// Shrouds turn in the overview, stop in focus, and only ever use the hairline colour.
let st = play((th) => scene(3, 40, {}, th), 60);
const turn = st.turn; assert(turn > 0.1);
st = play((th) => scene(3, 40, {}, th), 150, { focus: "n0" }, st);
const held = st.turn; st = play((th) => scene(3, 40, {}, th), 30, { focus: "n0" }, st);
assert(st.turn - held < 1e-4);
const shrouded = M.pose(s, st, { shrouds: true }); assert(shrouded.hub.shroud.length === 3 && shrouded.satellites.every((x) => x.shroud.length === 3));
assert.equal(M.pose(s, st).hub.shroud.length, 0);

const dotAt = (tps) => { const a = play((th) => scene(2, tps, {}, th), 60, { focus: "n0" }); return [a, play((th) => scene(2, tps, {}, th), 30, { focus: "n0" }, a)].map((x) => x.dot.n0); };
let [a, b] = dotAt(50); assert(Math.abs(((b - a + 9 * Math.PI) % (2 * Math.PI)) - Math.PI - G.omega(50)) < 1e-6);  // One second at omega(tps).
[a, b] = dotAt(null); assert.equal(a, b);

// Same input, same output.
assert.equal(prims(s, play((th) => scene(4, 40, {}, th), 100)), prims(s, play((th) => scene(4, 40, {}, th), 100)));
// Clicks: orb, a finger's width beside it, hub, empty.
const still = M.pose(s, M.step(M.initial(), s, { still: true })), o = still.satellites[2];
assert.equal(M.hit(still, o.x + 21, o.y), "n2"); assert.equal(M.hit(still, still.hub.x, still.hub.y), null); assert.equal(M.hit(still, 2, 2), null);
"""

CHAIN = SETUP + r"""
const dist = (p, q) => Math.hypot(p.x - q.x, p.y - q.y), size = (c) => Math.max(...c.w.map(Math.abs));
// Pinned at both ends, close to the resting arc and without kinks, for a minute on 1 to 8 chains.
for (const n of [1, 3, 8]) play((th) => scene(n, 40, {}, th), 1800, {}, undefined, (st, s) => {
  const p = M.pose(s, st);
  p.links.forEach((l, i) => {
    const sat = p.satellites[i], path = l.paths[0];
    assert(dist(path[0], p.hub) - p.hub.outer < 3.5); assert(Math.abs(dist(path.at(-1), sat) - sat.r - 5) < 3);
    for (let j = 2; j < path.length; j++) {
      const [a, b] = [j, j - 1].map((q) => Math.atan2(path[q].y - path[q - 1].y, path[q].x - path[q - 1].x));
      assert(Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b))) < 0.2, "kink " + (a - b));
    }
  });
});
// A state change sends one ripple that dies away. A long pause is not simulated.
const ripple = (fps, sec, from = "idle") => { let c = K.step(K.step(null, from, 0), "active", 1 / fps), peak = 0;
  for (let i = 1; i < Math.round(fps * sec); i++) { c = K.step(c, "active", 1 / fps); peak = Math.max(peak, size(c)); } return [c, peak]; };
assert(ripple(60, 1)[1] > 1.5 && ripple(60, 1)[1] < K.V.maxDev, "ripple " + ripple(60, 1)[1]); assert(size(ripple(60, 8)[0]) < 0.02);
let c = K.step(ripple(60, 0.2)[0], "active", 3600); assert(c.acc < K.V.h);
for (let i = 0; i < 400; i++) { c = K.step(c, i % 2 ? "idle" : "active", DT); assert(size(c) <= K.V.maxDev); } // Even when it flaps.
// The same picture at any frame rate, and small steps between frames.
const arcs = G.arcLink({ x: 0, y: 0 }, { x: 0, y: -200 }, 0.08), link = { ...G.chain(arcs, "active") }, zero = { x: 0, y: 0 };
const laid = (k) => K.lay(k, link, arcs, zero, 0).paths[0];
for (const sec of [0.5, 1]) for (const fps of [30, 144]) laid(ripple(fps, sec)[0]).forEach((p, i) => assert(dist(p, laid(ripple(60, sec)[0])[i]) < 1e-6, `${fps} fps`));
c = K.step(K.step(null, "idle", 0), "active", 0); let was = laid(c), jump = 0;
for (let i = 0; i < 288; i++) { c = K.step(c, "active", 1 / 144); const now = laid(c); jump = Math.max(jump, ...now.map((p, j) => dist(p, was[j]))); was = now; }
assert(jump < 0.45, "jump " + jump); // Without blending, frames alternate between nothing and a whole step.

let st;
// Offline: two pieces with a real gap, and the orb does not drift.
const off = (th) => scene(2, null, { online: false }, th); st = play(off, 200);
const s = off({}), p = M.pose(s, st), l = p.links[0]; assert.equal(l.paths.length, 2);
assert(dist(l.paths[0].at(-1), l.paths[1][0]) > 0.25 * s.links[0].length); assert(dist(p.satellites[0], s.satellites[0]) < 1e-9);
assert(!p.satellites[0].dot && l.beads.length === s.links[0].beads.length);

// Beads travel only when a rate was measured. Null and zero hold them where they are.
const moved = (tps) => { const make = (th) => scene(1, tps, {}, th), a = play(make, 60), b = play(make, 7, {}, a); return b.flow.n0 - a.flow.n0; };
assert(moved(40) > 3); assert.equal(moved(null), 0); assert.equal(moved(0), 0);
assert.match(scene(1, null).satellites[0].text, /tok\/s n\/a/);
// 8 satellites cost well under a frame.
const t0 = performance.now(); play((th) => scene(8, 200, {}, th), 200, {}, undefined, (x, y) => prims(y, x, { shrouds: true }));
const ms = (performance.now() - t0) / 200; assert(ms < 25, ms + " ms");
"""

INSPECTOR = SETUP + r"""
const { facts, held } = require("./dashboard/inspector.js");
const usage = { output_tokens: 60, duration_seconds: 2, duration_source: "backend" };
const state = { nodes: [{ node_id: "n0", last_usage: usage }], run: { tasks: [
  { status: "leased", claimed_by: "n0", claimed_at: 955, role: "developer", payload: { sub_loop_id: "api" }, lease_id: "SECRET" },
  { status: "leased", claimed_by: "coordinator-cloud", provider_id: "or", claimed_at: 990, role: "tester" }, { status: "done", claimed_by: "n0" }] } };
let rows = Object.fromEntries(facts(scene(1, null).satellites[0], state, [], 1000));
assert.deepEqual(rows, { Tier: "local-heavy", Status: "active", Rate: "tok/s n/a", "Last call": "60 tokens in 2.0 s (generation time)", "Working on": "api, held 45 s" });
assert.equal(Object.fromEntries(facts(scene(1, 42).satellites[0], state, [], 1000)).Rate, "42 tok/s");
const cloud = { id: "or", tier: "free-cloud", state: "cooldown", text: "429, 40 s left", tps: null, cool: { left: 39.2 } };
rows = Object.fromEntries(facts(cloud, state, [{ provider_id: "or", last_usage: { ...usage, duration_source: "wall" } }], 1000));
assert.equal(rows.Cooldown, "40 s left"); assert.equal(rows["Working on"], "tester, held 10 s"); assert.match(rows["Last call"], /including network/);
assert.equal(Object.fromEntries(facts({ ...cloud, id: "x", cool: null }, { nodes: [], run: null }, [], 1000))["Working on"], "nothing in this run");
assert.deepEqual([held(59.9), held(125), held(5400)], ["59 s", "2 min", "1.5 h"]);
"""


@pytest.mark.parametrize("script", [MOTION, CHAIN, INSPECTOR], ids=["motion", "chain", "inspector"])
def test_motion_layer(script):
    done = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr[-1500:]
