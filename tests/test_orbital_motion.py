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

// Particles: more and faster with the rate, capped, gone when null or zoomed in.
const count = (n, tps, o) => { const make = (th) => scene(n, tps, {}, th), x = play(make, 90, o); return M.pose(make(x.theta), x).satellites.reduce((a, q) => a + q.swarm.length, 0); };
assert(count(1, 5) < count(1, 50) && count(1, 50) < count(1, 200)); assert(count(1, 1e6) <= 24 && count(8, 1e6) <= 96);
assert.equal(count(3, null), 0); assert.equal(count(3, 0), 0); assert.equal(count(3, 200, { focus: "n1" }), 0);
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
const dist = (p, q) => Math.hypot(p.x - q.x, p.y - q.y);
// Pinned at both ends, near the resting arc, evenly beaded, for a minute of motion on 1 to 8 chains.
for (const n of [1, 3, 8]) play((th) => scene(n, 40, {}, th), 1800, {}, undefined, (st, s) => {
  const p = M.pose(s, st);
  p.links.forEach((l, i) => {
    const c = st.chains[l.id], sat = p.satellites[i], path = l.paths[0];
    assert(dist(path[0], p.hub) - p.hub.outer < 3.5); assert(Math.abs(dist(path[path.length - 1], sat) - sat.r - 5) < 0.6);
    c.pts.forEach((q, j) => assert(dist(q, c.rest[j]) <= K.V.maxDev + 1e-6));
    for (let j = 2; j < c.pts.length; j++) {  // No kinks: neighbouring links stay nearly in line.
      const a = Math.atan2(c.pts[j].y - c.pts[j - 1].y, c.pts[j].x - c.pts[j - 1].x), b = Math.atan2(c.pts[j - 1].y - c.pts[j - 2].y, c.pts[j - 1].x - c.pts[j - 2].x);
      assert(Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b))) < 0.45, "kink " + (a - b));
    }
    for (let j = 1; j < c.pts.length; j++) { // Links may go slack but not stretch.
      const ratio = dist(c.pts[j], c.pts[j - 1]) / dist(c.rest[j], c.rest[j - 1]); assert(ratio < 1.05 && ratio > 0.7, "length " + ratio); }
  });
});
// A long pause or a resize does not blow it up.
let st = play((th) => scene(3, 40, {}, th), 60);
st = M.step(st, scene(3, 40), { dt: 3600 }); st = M.step(st, scene(3, 40, {}, {}, { width: 1100, height: 620 }), { dt: DT });
assert(st.chains.n0.pts.every((q, j) => dist(q, st.chains.n0.rest[j]) < 1e-6));
// A state change sends a wave that dies away.
const link = G.arcLink({ x: 0, y: 0 }, { x: 0, y: -200 }, 0.08), zero = { x: 0, y: 0 };
let c = K.create(link, "idle"); for (let i = 0; i < 300; i++) c = K.step(c, link, "idle", zero, DT);
const calm = c.pts.map((p) => ({ ...p })), away = () => Math.max(...c.pts.map((p, i) => dist(p, calm[i])));
c = K.step(c, link, "active", zero, DT); let peak = 0; for (let i = 0; i < 20; i++) { c = K.step(c, link, "active", zero, DT); peak = Math.max(peak, away()); }
assert(peak > 0.8, "wave " + peak); for (let i = 0; i < 300; i++) c = K.step(c, link, "active", zero, DT); 
assert(Math.max(...c.pts.map((p) => Math.hypot(p.x - p.px, p.y - p.py))) < 1e-4 && away() < 0.05);  // Back in the same shape.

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
