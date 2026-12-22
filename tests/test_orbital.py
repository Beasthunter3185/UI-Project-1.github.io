"""The orbital mapper's formulas, checked numerically, and the generated reference SVG."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ORBITAL = Path(__file__).resolve().parents[1] / "docs" / "orbital"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

SCRIPT = r"""
const assert = require("assert"), G = require("./orbital-geometry.js"), F = require("./fixtures.js");
const near = (a, b, e = 1e-6) => assert(Math.abs(a - b) <= e, `${a} != ${b}`);
const view = (o = {}) => ({ width: 390, height: 540, ...o });
const copy = (x) => JSON.parse(JSON.stringify(x));

// Arc length: the closed form equals a fine polyline, and beads are evenly spaced along it.
for (const sag of [0.08, -0.22, 0.35, 0]) {
  const l = G.arcLink({ x: 10, y: 20 }, { x: 300, y: 140 }, sag, 12, 30);
  let sum = 0; const N = 20000;
  for (let i = 0; i < N; i++) { const p = l.at(l.length * i / N), q = l.at(l.length * (i + 1) / N); sum += Math.hypot(p.x - q.x, p.y - q.y); }
  near(sum, l.length, 1e-3);
  const p0 = l.at(0), p1 = l.at(l.length);
  near(Math.hypot(p0.x - 10, p0.y - 20), 12); near(Math.hypot(p1.x - 300, p1.y - 140), 30);
  const c = G.chain(l, "active", { flow: 5 });
  c.beads.slice(1).forEach((b, i) => near(Math.abs(b.s - c.beads[i].s) % c.length, c.spacing, 1e-6));
}
{ // Offline leaves a real gap; blocked and active differ by shape, not only colour.
  const l = G.arcLink({ x: 0, y: 0 }, { x: 300, y: 0 }, 0.08), shapes = (s) => new Set(G.chain(l, s).beads.map((b) => b.shape));
  const off = G.chain(l, "offline");
  assert.equal(off.arcs.length, 2); assert(off.beads.every((b) => Math.abs(b.s - l.length / 2) >= l.length * 0.15));
  assert.deepEqual([...shapes("blocked")], ["bar"]); assert.deepEqual([...shapes("active")], ["dot"]); assert.deepEqual([...shapes("idle")], ["ring"]);
}
// Rates.
assert.equal(G.omega(null), 0); assert.equal(G.omega(0), 0); assert.equal(G.omega(NaN), 0);
assert(G.omega(5) < G.omega(50) && G.omega(50) < G.omega(200)); near(G.omega(200), G.P.wMax); near(G.omega(1e6), G.P.wMax);
assert.equal(G.rollingTps([], 100), null);
near(G.rollingTps([{ t0: 60, t1: 80, tokens: 200 }], 100, 30), 100 / 30);  // Half the job is inside the window.
near(G.rollingTps([{ t0: 0, t1: 10, tokens: 200 }], 100, 30), 0);

// Hub precedence, and one test per fixture.
const states = Object.fromEntries(Object.entries(F).map(([n, s]) => [n, G.mapState(s, view())]));
assert.deepEqual(Object.values(states).map((s) => s.hub.state), ["RUNNING", "RUNNING", "GATED", "BLOCKED", "IDLE", "RUNNING"]);
const both = copy(F.gated); both.run.stage = "BLOCKED"; assert.equal(G.mapState(both, view()).hub.state, "BLOCKED");
const other = copy(F.running); other.actionItems = [{ trigger: "schema_needs_approval", status: "open", run_id: "another" }];
assert.equal(G.mapState(other, view()).hub.state, "RUNNING");
assert.equal(states.running.hub.rings[2].segments.filter((s) => s.lit).length, 3);
const link = (s) => Object.fromEntries(states[s].links.map((l) => [l.id, l.state]));
assert.deepEqual(link("degraded"), { "pc-worker-1": "active", "openrouter-free": "cooldown", "node-light": "offline" });
assert.equal(link("blocked")["pc-worker-1"], "blocked");
const full = copy(F.running); full.limits.providers[0].requests_in_window = 20;
assert.equal(G.mapState(full, view()).links[1].state, "cooldown");
assert(states.unmeasured.satellites.every((s) => s.loops.every((l) => l.omega === 0)) && /n\/a/.test(states.unmeasured.satellites[0].text));
assert(states.degraded.satellites.slice(1).every((s) => s.loops.every((l) => l.omega === 0)));
const [h, c, l] = states.running.satellites; near((h.r / l.r) ** 2, 3.5); near((c.r / l.r) ** 2, 1.56);
{ // A review task belongs to its parent's sub-loop.
  const s = copy(F.running); s.run.tasks.push({ task_id: "rev", parent_task_id: "t-api", status: "leased", claimed_by: "node-light", claimed_at: 990, payload: { review: true } });
  const light = G.mapState(s, view()).satellites.find((x) => x.id === "node-light");
  assert.deepEqual(light.loops.map((x) => [x.id, x.state]), [["api", "active"], ["lint", "active"]]);
}
// Determinism, and orbs always on their ellipse.
assert.deepStrictEqual(G.mapState(F.running, view()), G.mapState(copy(F.running), view()));
for (const s of states.running.satellites) for (const o of s.loops) {
  const dx = o.orb.x - o.x, dy = o.orb.y - o.y, u = dx * Math.cos(o.tilt) + dy * Math.sin(o.tilt), v = -dx * Math.sin(o.tilt) + dy * Math.cos(o.tilt);
  near((u / o.a) ** 2 + (v / o.b) ** 2, 1);
}
// Phase: moves with time, is clamped after a stall, and is frozen by reduced motion.
const c0 = { flow: 0, theta: {} }, live = G.mapState(F.running, view({ clock: c0 }));
const c1 = G.advance(c0, live, 0.05), c2 = G.advance(c0, live, 60);
near(c1.theta.auth - live.satellites[0].loops.find((x) => x.id === "auth").theta, G.omega(42) * 0.05);
assert(c2.flow <= G.P.flowPx * G.P.dtMax + 1e-9);
const fast = copy(F.running); fast.tps["pc-worker-1"] = 200;  // A rate change must not move the orb.
near(G.mapState(fast, view({ clock: c1 })).satellites[0].loops[1].orb.x, G.mapState(F.running, view({ clock: c1 })).satellites[0].loops[1].orb.x);
const rm = G.mapState(F.running, view({ clock: c1, reducedMotion: true }));
assert.strictEqual(G.advance(c1, rm, 0.05), c1); assert(rm.satellites[0].loops[1].orb.tail > 0);

// Everything stays on the stage for 0-9 satellites, from a 320 px phone up.
for (const [width, height] of [[320, 420], [390, 540], [780, 760], [1120, 640]]) for (let n = 0; n <= 9; n++) {
  const s = copy(F.running);
  s.providers = []; s.nodes = Array.from({ length: n }, (_, i) => ({ node_id: "n" + i, vram_mb: i % 2 ? 0 : 16000, online: true, compute_enabled: true }));
  s.run.tasks.forEach((t, i) => { t.provider_id = null; t.claimed_by = i < 4 && n ? "n" + (i % n) : null; });
  const g = G.mapState(s, { width, height }), at = `${width}x${height} n=${n}`;
  assert(!/NaN|null,"y"/.test(JSON.stringify(g, (k, v) => Number.isNaN(v) ? "NaN" : v)), at);
  assert.equal(g.hidden.satellites, Math.max(0, n - 8), at);
  for (const x of g.satellites) assert(x.x - x.ex >= 0 && x.x + x.ex <= width && x.y - x.ey >= 0 && x.y + x.ey <= height, at + " " + x.id);
  for (const q of g.queue) assert(q.x > 0 && q.x < width && q.y > 0 && q.y + 20 < height, at + " queue");
  for (const a of g.satellites) for (const b of g.satellites) if (a !== b) assert(Math.hypot(a.x - b.x, a.y - b.y) > a.r + b.r, at + " overlap");
}
"""


def run(*args):
    return subprocess.run(["node", *args], cwd=ORBITAL, capture_output=True, text=True, encoding="utf-8")


def test_mapper_formulas_states_and_bounds():
    result = run("-e", SCRIPT)
    assert result.returncode == 0, result.stderr


def test_mapper_is_small_and_pure():
    source = (ORBITAL / "orbital-geometry.js").read_text(encoding="utf-8")
    assert len(source.splitlines()) <= 250
    code = re.sub(r"//.*", "", source)
    assert not re.search(r"Date\.now|Math\.random|document|fetch\(|requestAnimationFrame", code)


def test_reference_svg_is_current_and_vector_only(tmp_path):
    result = run("build-svg.js", str(tmp_path / "out.svg"))
    assert result.returncode == 0, result.stderr
    svg = (ORBITAL / "orbital-reference.svg").read_text(encoding="utf-8")
    assert (tmp_path / "out.svg").read_text(encoding="utf-8") == svg  # Else rerun build-svg.js.
    assert not re.search(r"<image|<filter|Gradient|<script|href=|url\(|NaN|undefined", svg)


DUST_SCRIPT = r"""
const assert = require("assert"), G = require("./orbital-geometry.js"), R = require("./orbital-render.js");
const { D, dust } = require("./orbital-dust.js"), F = require("./fixtures.js");
for (const [width, height] of [[320, 420], [390, 540], [780, 760], [1120, 640]]) {
  const scene = G.mapState(F.running, { width, height }), before = JSON.stringify(scene);
  for (const time of [0, 1, 5000]) {
    const dots = dust(scene, { time });
    assert.deepStrictEqual(dots, dust(scene, { time }));
    assert(dots.length > 60 && dots.length <= D.max, `${width}: ${dots.length}`);
    for (const d of dots) {
      assert(d.x - d.r >= 0 && d.x + d.r <= width && d.y - d.r >= 0 && d.y + d.r <= height);
      assert(d.op > 0 && d.op <= 0.18 && d.r >= 0.6 && d.r <= 2.2);
    }
  }
  assert.notDeepStrictEqual(dust(scene), dust(scene, { time: 1 }));
  assert.notDeepStrictEqual(dust(scene), dust(scene, { seed: 8 }));
  assert.equal(JSON.stringify(scene), before);
  // Off by default; when on it is only added underneath.
  const plain = R.primitives(scene), dots = dust(scene), dusty = R.primitives(scene, dots);
  assert.deepStrictEqual(dusty.slice(dots.length), plain);
}
// State does not change the dust, so it cannot be mistaken for data.
const at = (s) => dust(G.mapState({ ...s, tps: {} }, { width: 390, height: 540 }));
assert.deepStrictEqual(at(F.running), at(F.blocked));
"""

CONTRAST_SCRIPT = r"""
const assert = require("assert"), { T } = require("./orbital-render.js");
const lum = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255)
  .map((v) => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
for (const bg of [T.bg, T.panel]) {
  for (const k of ["ink", "muted"]) assert(ratio(T[k], bg) >= 7, k);
  assert(ratio(T.hub, bg) >= 4.5);
  for (const k of ["GATED", "RUNNING", "BLOCKED", "IDLE", "active", "cooldown", "blocked", "idle", "offline"]) assert(ratio(T[k], bg) >= 3, `${k} ${ratio(T[k], bg)}`);
}
const states = [T.GATED, T.active, T.cooldown, T.blocked, T.idle, T.offline];
assert.equal(new Set(states).size, 6); assert(!states.includes(T.rose) && !states.includes(T.hub));
"""


@pytest.mark.parametrize("script", [DUST_SCRIPT, CONTRAST_SCRIPT], ids=["dust", "contrast"])
def test_dust_and_palette(script):
    result = run("-e", script)
    assert result.returncode == 0, result.stderr


def test_dust_is_seeded_not_random():
    source = (ORBITAL / "orbital-dust.js").read_text(encoding="utf-8")
    code = re.sub(r"//.*", "", source)
    assert not re.search(r"Date\.now|Math\.random|document|requestAnimationFrame", code)
