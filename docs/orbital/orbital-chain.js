// Bead chains as Verlet points with a maximum spacing, pinned to the hub and the satellite. Pure:
// step() returns a new chain. They stay near the mapper's arc. Constants: orbital-spec.md, section 10.
(function (root) {
  const V = Object.freeze({ points: 12, h: 1 / 60, dtMax: 0.1, passes: 5, drag: 0.05, pull: 45, gravity: 70,
    slack: 1.01, maxDev: 7, pluck: 1.2, gap: 0.3, smooth: 4 });

  // Resting points along the arc. An offline chain is two halves with the middle missing.
  function restPoints(link, broken) {
    const L = link.length, half = V.points / 2, edge = L * (1 - V.gap) / 2;
    return Array.from({ length: V.points }, (_, i) => {
      const s = !broken ? L * i / (V.points - 1) : i < half ? edge * i / (half - 1) : L - edge * (V.points - 1 - i) / (half - 1);
      const { x, y } = link.at(s);
      return { x, y };
    });
  }

  function create(link, state) {
    const broken = state === "offline", rest = restPoints(link, broken);
    return { state, broken, rest, pts: rest.map((p) => ({ x: p.x, y: p.y, px: p.x, py: p.y })), acc: 0 };
  }

  const moved = (a, b) => Math.hypot(a.x - b.x, a.y - b.y) > 0.5;

  // off: how far the satellite end has drifted from its resting place.
  function step(old, link, state, off, dt) {
    const last = V.points - 1, broken = state === "offline", rest = restPoints(link, broken);
    if (!old || old.broken !== broken || moved(old.rest[0], rest[0]) || moved(old.rest[last], rest[last])) return create(link, state);
    const pts = old.pts.map((p) => ({ ...p })), half = V.points / 2;
    if (old.state !== state) { // A state change plucks the chain once, and the wave dies away.
      const dx = rest[last].x - rest[0].x, dy = rest[last].y - rest[0].y, c = Math.hypot(dx, dy) || 1;
      for (let i = 1; i < 4; i++) { pts[i].px += dy / c * V.pluck; pts[i].py -= dx / c * V.pluck; }
    }
    let acc = old.acc + Math.min(Math.max(dt, 0), V.dtMax); // A long pause is never simulated in one go.
    const joined = (i) => !broken || i !== half - 1;
    const pin = () => {
      Object.assign(pts[0], rest[0]);
      pts[last].x = rest[last].x + off.x; pts[last].y = rest[last].y + off.y;
    };
    for (; acc >= V.h - 1e-9; acc -= V.h) {
      pts.forEach((p, i) => {
        const u = i / last, tx = rest[i].x + off.x * u, ty = rest[i].y + off.y * u;
        const vx = (p.x - p.px) * (1 - V.drag), vy = (p.y - p.py) * (1 - V.drag), h2 = V.h * V.h;
        p.px = p.x; p.py = p.y;
        p.x += vx + (tx - p.x) * V.pull * h2; p.y += vy + ((ty - p.y) * V.pull + V.gravity) * h2;
      });
      for (let n = 0; n < V.passes; n++) {
        pin();
        for (let i = 0; i < last; i++) if (joined(i)) {
          const a = pts[i], b = pts[i + 1], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1e-6;
          const want = Math.hypot(rest[i + 1].x - rest[i].x, rest[i + 1].y - rest[i].y) * V.slack;
          if (d <= want) continue; // A chain pulls but never pushes; pushing makes it buckle.
          const m = (d - want) / d / 2;
          a.x += dx * m; a.y += dy * m; b.x -= dx * m; b.y -= dy * m;
        }
      }
      pts.forEach((p, i) => { // Hard limit, so a chain can never reach a caption.
        const dx = p.x - rest[i].x, dy = p.y - rest[i].y, d = Math.hypot(dx, dy);
        if (d > V.maxDev) { p.x = rest[i].x + dx * V.maxDev / d; p.y = rest[i].y + dy * V.maxDev / d; }
      });
      pin();
    }
    return { state, broken, rest, pts, acc };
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

  // Puts the mapper's beads on the moving chain. Shapes and counts stay the mapper's; only active
  // beads travel, by `flow` px. Beads are evenly spaced along the chain as it lies now.
  function lay(chain, link, flow) {
    const { length: L, spacing: d, beads, state } = link, half = V.points / 2, edge = L * (1 - V.gap) / 2;
    const paths = chain.broken ? [curve(chain.pts.slice(0, half)), curve(chain.pts.slice(half))] : [curve(chain.pts)];
    const at = paths.map(sampler), f = (((flow / d + 0.5) % 1) + 1) % 1;
    return { ...link, paths, beads: beads.map((b, i) => {
      const s = state === "active" ? d * (i + f) : b.s;
      const p = !chain.broken ? at[0](s / L) : s < L / 2 ? at[0](s / edge) : at[1]((s - L + edge) / edge);
      return { ...b, ...p, s };
    }) };
  }

  const api = { V, create, step, curve, sampler, lay };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.OrbitalChain = api;
})(typeof window !== "undefined" ? window : globalThis);
