// Bead chains: a ripple carried by Verlet points, laid on the mapper's arc. Pure. Only the ripple is
// simulated, as px away from the arc with both ends at zero, so a moving satellite cannot jerk it.
// Constants: orbital-spec.md, section 10.
(function (root) {
  const V = Object.freeze({ points: 12, h: 1 / 60, dtMax: 0.05, drag: 0.03, wave: 200, pull: 6, pluck: 0.75, maxDev: 7, gap: 0.3, smooth: 4 });
  const LAST = V.points - 1, HALF = V.points / 2;

  const create = (state) => ({ state, w: new Array(V.points).fill(0), was: new Array(V.points).fill(0), acc: 0 });

  // Fixed 1/60 s steps, whatever the frame rate. The rest of a step stays in acc, and lay() blends it in.
  function step(old, state, dt) {
    if (!old) return create(state);
    let { w, was } = old, acc = old.acc + Math.min(Math.max(dt, 0), V.dtMax);
    if (old.state !== state) was = was.map((p, i) => p - (i > 0 && i < 4 ? V.pluck : 0)); // One ripple per change of state.
    for (; acc >= V.h - 1e-9; acc -= V.h) {
      const next = w.map((p, i) => {
        if (i === 0 || i === LAST) return 0;
        const cut = state === "offline"; // The two pieces do not pull on each other.
        const a = cut && i === HALF ? p : w[i - 1], b = cut && i === HALF - 1 ? p : w[i + 1];
        const force = V.wave * (a + b - 2 * p) - V.pull * p;
        return Math.min(V.maxDev, Math.max(-V.maxDev, p + (p - was[i]) * (1 - V.drag) + force * V.h * V.h));
      });
      was = w; w = next;
    }
    return { state, w, was, acc: Math.max(0, acc) };
  }

  function curve(pts) { // Catmull-Rom through the points, so few of them still look round.
    const out = [];
    for (let i = 0; i < pts.length - 1; i++) {
      const [a, b, c, d] = [pts[Math.max(0, i - 1)], pts[i], pts[i + 1], pts[Math.min(pts.length - 1, i + 2)]];
      for (let j = 0; j < V.smooth; j++) {
        const t = j / V.smooth, f = (k) => 0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t
          + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t * t * t);
        out.push({ x: f("x"), y: f("y") });
      }
    }
    const e = pts[pts.length - 1];
    return [...out, { x: e.x, y: e.y }];
  }

  function sampler(path) { // u in [0, 1] of the path's own length -> point and direction.
    const sum = [0];
    for (let i = 1; i < path.length; i++) sum.push(sum[i - 1] + Math.hypot(path[i].x - path[i - 1].x, path[i].y - path[i - 1].y));
    return (u) => {
      const s = Math.min(1, Math.max(0, u)) * sum[sum.length - 1];
      let i = 1;
      while (i < path.length - 1 && sum[i] < s) i++;
      const a = path[i - 1], b = path[i], t = (s - sum[i - 1]) / (sum[i] - sum[i - 1] || 1);
      return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t, angle: Math.atan2(b.y - a.y, b.x - a.x) };
    };
  }

  // Puts the mapper's beads on the chain. arc: the arc as it is now. off: the satellite's bob, spread
  // smoothly along the chain. Shapes and counts stay the mapper's; only active beads travel, by `flow` px.
  function lay(chain, link, arc, off, flow) {
    const { length: L, spacing: d, beads, state } = link, broken = state === "offline", edge = L * (1 - V.gap) / 2, mix = chain.acc / V.h;
    const pts = chain.w.map((w, i) => {
      const s = !broken ? L * i / LAST : i < HALF ? edge * i / (HALF - 1) : L - edge * (LAST - i) / (HALF - 1);
      const p = arc.at(s), u = s / L, e = u * u * (3 - 2 * u), r = chain.was[i] + (w - chain.was[i]) * mix;
      return { x: p.x - Math.sin(p.angle) * r + off.x * e, y: p.y + Math.cos(p.angle) * r + off.y * e };
    });
    const paths = broken ? [curve(pts.slice(0, HALF)), curve(pts.slice(HALF))] : [curve(pts)];
    const at = paths.map(sampler), f = (((flow / d + 0.5) % 1) + 1) % 1;
    return { ...link, paths, beads: beads.map((b, i) => {
      const s = state === "active" ? d * (i + f) : b.s;
      const p = !broken ? at[0](s / L) : s < L / 2 ? at[0](s / edge) : at[1]((s - L + edge) / edge);
      return { ...b, ...p, s };
    }) };
  }

  const api = { V, create, step, curve, sampler, lay };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.OrbitalChain = api;
})(typeof window !== "undefined" ? window : globalThis);
