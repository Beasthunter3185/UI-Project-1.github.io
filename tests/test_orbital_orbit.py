"""The uneven faux-Z orbit and the tokens/sec dot cloud (docs/orbital)."""
import shutil
import subprocess

import pytest
from test_orbital_motion import ROOT, SETUP

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
MORE = SETUP + r"""
const O = require("./docs/orbital/orbital-orbit.js"), C = require("./docs/orbital/orbital-cloud.js"), F = require("./docs/orbital/fixtures.js");
const TAU = Math.PI * 2, gap = (p, q) => Math.hypot(p.x - q.x, p.y - q.y);
const SIZES = [[320, 420], [390, 540], [620, 560], [900, 600], [1100, 620]];
"""

ORBIT = MORE + r"""
// Slots: once around, clearly uneven, never closer than the floor, and always the same.
for (let n = 2; n <= 8; n++) for (const share of [0.7, 0.88]) {
  const gaps = O.slots(n, share).map((s) => s.gap), even = TAU / n;
  assert(Math.abs(gaps.reduce((a, b) => a + b, 0) - TAU) < 1e-9 && Math.min(...gaps) >= even * share - 1e-9);
  assert(Math.max(...gaps) - Math.min(...gaps) > even * (1 - share)); assert.deepEqual(O.slots(n, share), O.slots(n, share));
}
assert(Math.min(...O.slots(5, 0.7).map((s) => s.gap)) * 360 / TAU >= 50);

// At every angle and size: on the stage, captions apart, near orbs drawn later, no ring, input untouched.
const boxes = (s) => s.satellites.map((q) => { const half = Math.max(q.label.length, q.text.length) * 3, x = Math.min(s.width - half - 6, Math.max(half + 6, q.caption.x));
  const lines = q.loops.length ? 3 : 2, y = q.caption.y + (q.caption.above ? (3 - lines) * 14 : 0); return { l: x - half, r: x + half, t: y - 10, b: y + (lines - 1) * 14 + 2, op: q.captionFade }; });
const overlap = (b) => { let most = 0; for (let j = 0; j < b.length; j++) for (let m = 0; m < j; m++) if (!(b[j].op <= 0.5 || b[m].op <= 0.5))
  most = Math.max(most, Math.min(Math.min(b[j].r, b[m].r) - Math.max(b[j].l, b[m].l), Math.min(b[j].b, b[m].b) - Math.max(b[j].t, b[m].t))); return most; };
let crowded = 0;
for (const [width, height] of SIZES) for (let n = 1; n <= 8; n++) {
  const s = scene(n, 40, {}, {}, { width, height }), before = JSON.stringify(s);
  s.satellites.forEach((q, i) => { q.label = "pc-worker-0" + i; });
  const even = overlap(boxes(s)); crowded += even > 1; // 7 or 8 busy nodes at 320 px collide even when evenly spaced.
  for (let i = 0; i < 90; i++) {
    const at = i / 90 * TAU, a = O.arrange({ ...O.initial(), turn: at, sway: at }, s, { still: true }).scene, b = boxes(a);
    a.satellites.forEach((q, j) => { assert(q.x - q.ex >= 0 && q.x + q.ex <= width && b[j].t >= 0 && b[j].b <= height, `${width} n${n}`);
      assert(q.r / s.satellites[j].r > 0.91 && q.r / s.satellites[j].r < 1.09 && q.depthOp >= 0.8 && q.depthOp <= 1); });
    const now = overlap(b); assert(now < (even > 1 ? even + 4 : 1), `captions ${width} n${n}: ${now}, evenly spaced ${even}`);
    assert.equal(a.guide, null);
  }
  s.satellites.forEach((q, i) => { q.label = "n" + i; }); assert.equal(JSON.stringify(s), before);
}
assert.equal(crowded, 2);
const big = scene(5, 40, {}, {}, { width: 1100, height: 620 }), first = O.arrange(O.initial(), big, { still: true });
const drawn = R.primitives(M.pose(first.scene, M.step(M.initial(), first.scene, { still: true })));
const order = [...first.scene.satellites].sort((a, b) => a.z - b.z).map((s) => drawn.findIndex((p) => p.t === "arc" && p.fill === R.T.panel && Math.abs(p.x - s.x) < 1e-6 && Math.abs(p.y - s.y) < 1e-6));
assert(order.every((v, i) => v >= 0 && (!i || v > order[i - 1])) && drawn.findIndex((p) => p.t === "text" && p.s === "n0") > Math.max(...order));

// Slow, stops for a focused orb, stands still without motion.
const run = (st, make, sec, opts = {}, each) => { let r; for (let i = 0; i < sec / DT; i++) { r = O.arrange(st, make(i * DT), { dt: DT, ...opts }); if (each) each(r.scene, r.state, i); st = r.state; } return r; };
for (const [width, height] of SIZES) { let was = null; run(first.state, () => scene(5, 40, {}, {}, { width, height }), 60, {}, (s) => {
  if (was) s.satellites.forEach((q, i) => assert(gap(q, was.satellites[i]) / DT < 7, "px/s " + gap(q, was.satellites[i]) / DT)); was = s; }); }
assert.equal(run(first.state, () => big, 1, { hold: 1 }).state.turn, first.state.turn);
assert.deepEqual(O.arrange(first.state, big, { still: true, dt: 9 }), O.arrange(first.state, big, { still: true }));
const turned = run(first.state, () => big, 10).state.turn; assert(Math.abs(turned - 10 / 480 * TAU) < 1e-3);

// Links, beads and edges move smoothly through joins, claims and a turn: no pops, no jumps.
const world = (w, h, n, tasks) => G.mapState({ ...F.running, nodes: ids(n).map((id) => ({ node_id: id, online: true, compute_enabled: true, vram_mb: 12000 })), providers: [], tps: {},
  run: { run_id: "r", stage: "RUN", status: "running", tasks } }, { width: w, height: h });
const T = (sub, by, deps = []) => ({ task_id: sub, status: by ? "leased" : "queued", claimed_by: by, payload: { sub_loop_id: sub, depends_on: deps } });
for (const [w, h] of [[390, 540], [1100, 620]]) {
  const pace = {};
  let st = O.arrange(O.initial(), world(w, h, 4, [T("a", "n1"), T("b", null, ["a"]), T("c", "n3", ["a"])]), { dt: 0 }).state, was = null, pops = 0, frames = 0;
  run(st, (t) => world(w, h, t < 5 ? 4 : 5, [T("a", "n1"), T("b", null, ["a"]), T("c", "n3", ["a"]), T("d", t < 10 ? null : "n0")]), 480, {}, (s) => {
    s.links.forEach((l, i) => { const q = s.satellites[i]; assert(Math.abs(gap(l.tip, q) - q.r - 5) < 1e-6 && Math.abs(l.spacing * Math.round(l.length / l.spacing) - l.length) < 1e-6); });
    if (was) { s.satellites.forEach((q) => { const p = was.satellites.find((x) => x.id === q.id); if (!p) return;
      const v = gap(p, q); assert(v < 6 && Math.abs(v - (pace[q.id] || 0)) < 1, `jump ${v} after ${pace[q.id]}`); pace[q.id] = v; }); // Speeds up softly too.
      s.edges.forEach((e) => { const p = was.edges.find((x) => x.from === e.from && x.to === e.to); if (p) { assert(gap(e.tip, p.tip) < 6, `edge ${gap(e.tip, p.tip)}`); pops += p.beads.length !== e.beads.length; } });
      s.links.forEach((l) => { const p = was.links.find((x) => x.id === l.id); pops += !!p && p.state === l.state && p.beads.length !== l.beads.length; }); }
    was = s; frames++; });
  assert(pops <= 8, `${w}: ${pops} bead changes in ${frames} frames`);
}
"""

CLOUD = MORE + r"""
// One satellite. rate(t) and state(t) are what the API says at t; readings arrive every 4 s, like the polls.
const sim = (rate, state, sec, o = {}) => {
  const { width = 1100, n = 1, fps = 30, from = 0, each, still } = o; let st = o.st || C.initial();
  for (let i = 0; i <= sec * fps; i++) {
    const now = from + i / fps, at = Math.floor(now / 4 + 1e-9) * 4;
    const s = { width, satellites: ids(n).map((id) => ({ id, r: 25, state: state(at), tps: rate(at) })) };
    st = C.step(st, s, { now, at, dt: 1 / fps, still }); if (each) each(st, now, s);
  }
  return st;
};
const lit = (st, id = "n0") => (st.sats[id] ? st.sats[id].alpha.reduce((a, b) => a + b, 0) : 0), always = (v) => () => v;
const smooth = () => { let was = null; return (st, now, s) => { // Never a pop: no dot changes by more than a tenth in a frame.
  const a = st.sats.n0.alpha; if (was) for (let i = 0; i < Math.max(a.length, was.length); i++) assert(Math.abs((a[i] || 0) - (was[i] || 0)) < 0.1, "flash"); was = a; }; };

// n/a, then 23, then 160: about one dot per token/sec, up to the cap, arriving one by one.
assert.equal(lit(sim(always(null), always("active"), 20)), 0); assert.equal(lit(sim(always(0), always("active"), 20)), 0);
const seen = {}; const look = smooth();
sim((t) => (t < 8 ? null : t < 40 ? 23 : 160), always("active"), 60, { each: (st, now, s) => { look(st, now, s); seen[now.toFixed(1)] = lit(st); } });
assert.equal(seen["7.9"], 0); assert(seen["8.5"] > 0 && seen["8.5"] < 10); assert.equal(seen["20.0"], 23); assert(seen["41.0"] > 23 && seen["41.0"] < 40); assert.equal(seen["50.0"], 48);
// Caps: per satellite, in total, and lighter on phones.
const all = (width, n, tps) => { const st = sim(always(tps), always("active"), 30, { width, n }); return ids(n).map((id) => Math.round(lit(st, id))); };
assert.deepEqual(all(1100, 1, 1e6), [48]); assert(all(1100, 8, 1e6).reduce((a, b) => a + b) <= 120);
assert.deepEqual(all(390, 1, 1e6), [24]); assert.deepEqual(all(390, 1, 23), [12]); assert(all(390, 8, 1e6).reduce((a, b) => a + b) <= 60);

// Work ends at 20 s, and the server's rate slides to null by 50 s. Count and speed hold for 30 s, then fade together.
const speed = {}; const calm = smooth(), n = {};
sim((t) => (t < 20 ? 30 : t < 50 ? 30 * (50 - t) / 30 : null), (t) => (t < 20 ? "active" : "idle"), 90, { each: (st, now, s) => { calm(st, now, s); n[now.toFixed(0)] = lit(st); speed[now.toFixed(0)] = st.sats.n0.w; } });
for (const t of [19, 30, 40, 45]) { assert.equal(n[t], 30, `${t} s: ${n[t]}`); assert(Math.abs(speed[t] - G.omega(30)) < 1e-3, "speed " + t); }
assert(n[55] < 28 && n[55] > 10 && speed[55] < speed[45] && speed[55] > 0, `${n[55]}`); assert(n[62] < n[55]); assert.equal(n[72], 0); assert(speed[80] < 1e-3);
// A handoff: 10 s without a rate between two calls changes nothing.
const steady = []; sim((t) => (t >= 20 && t < 32 ? null : 30), (t) => (t >= 20 && t < 32 ? "idle" : "active"), 60, { each: (st, now) => { if (now > 10) steady.push(lit(st)); } });
assert(steady.every((v) => v === 30));

// Back after a hidden tab: already settled, at once. Old readings do not count as new.
const live = sim(always(30), always("active"), 12), s = { width: 1100, satellites: [{ id: "n0", r: 25, state: "active", tps: 30 }] };
assert.equal(lit(C.step(live, s, { now: 25, at: 12, dt: 0 })), 30); assert.equal(lit(C.step(live, s, { now: 300, at: 12, dt: 0 })), 0);
// Offline empties in about 3 s; no motion changes nothing.
const gone = {}; sim(always(48), always("offline"), 5, { st: live, from: 12, each: (st, now) => { gone[now.toFixed(1)] = lit(st); } });
assert(gone["12.5"] > 0 && gone["16.0"] === 0); assert.equal(C.step(live, s, { now: 99, still: true }), live);
// The same at 30 and 144 frames a second.
assert(Math.abs(lit(sim(always(30), always("active"), 2)) - lit(sim(always(30), always("active"), 2, { fps: 144 }))) < 1);

// Dots pass on both sides, stay off the captions, and fade in focus. They never touch the text.
const full = sim(always(1e6), always("active"), 20);
for (let i = 0; i < 200; i++) { full.sats.n0.ang = i / 7; for (const [r, k] of [[30, 1], [25, 0.8], [10, 0.62], [16, 0.62]]) { const d = C.dots(full, { id: "n0", r }, k);
  assert(d.some((p) => p.z > 0) && d.some((p) => p.z < 0)); for (const p of d) assert(Math.abs(p.y) + p.r <= r + 8, `${r}: ${p.y}`); } }
const sc = scene(2, null), st = M.step(M.initial(), sc, { dt: DT }), cloud = () => C.dots(full, { id: "n0", r: 25 }, 1);
const p = M.pose(sc, st, { cloud }); assert.equal(p.satellites[0].swarm.length, 48); assert.equal(p.satellites[0].text, "active, tok/s n/a");
assert.equal(M.pose(sc, play(() => sc, 120, { focus: "n0" }, st), { cloud }).satellites[0].swarm.length, 0);
assert.equal(M.pose(sc, M.step(M.initial(), sc, { still: true }), { cloud }).satellites[0].swarm.length, 0);
"""


@pytest.mark.parametrize("script", [ORBIT, CLOUD], ids=["orbit", "cloud"])
def test_orbit_and_cloud(script):
    done = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr[-1500:]


def test_pure_modules_read_no_clock():
    for name in ("orbital-orbit.js", "orbital-cloud.js", "orbital-chain.js"):
        code = "\n".join(line.split("//")[0] for line in (ROOT / "docs/orbital" / name).read_text(encoding="utf-8").splitlines())
        assert not any(word in code for word in ("Date.now", "performance", "Math.random", "document")), name
