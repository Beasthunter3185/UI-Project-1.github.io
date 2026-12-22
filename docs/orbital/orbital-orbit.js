// Rearranges a mapped scene: uneven slots, one slow shared turn and a depth cue, instead of a regular
// polygon on a ring. Pure: arrange() returns the next state and a new scene in the mapper's shape, so
// everything downstream works unchanged. Constants: orbital-spec.md, section 11.
(function (root) {
  const node = typeof module !== "undefined" && module.exports;
  const G = node ? require("./orbital-geometry.js") : root.Orbital;
  const TAU = Math.PI * 2, GOLD = 0.6180339887;
  const O = Object.freeze({ wide: 600, turn: TAU / 480, sway: TAU / 36, swayRate: TAU / 60, // Turn: 8 minutes.
    share: [0.7, 0.88, 0.99], crowd: 6, scale: 0.08, fade: [0.2, 0.1], above: -0.25, slack: 0.06, glide: 2.4, dtMax: 0.05,
    appear: 0.6, flip: 0.5, recount: [0.7, 1.45] });
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));

  const initial = () => ({ turn: 0, sway: 0, size: "", at: {}, seen: {}, side: {}, bow: {}, count: {} });

  // Start angle and following gap of each slot. The smallest gap is `share` of an even one.
  function slots(n, share) {
    const raw = Array.from({ length: n }, (_, i) => ((i + 1) * GOLD) % 1), mean = raw.reduce((a, b) => a + b, 0) / n;
    const low = Math.min(...raw.map((v) => v - mean)) || -1, out = [];
    let a = -Math.PI / 2;
    for (const v of raw) { const gap = TAU / n * (1 + (v - mean) / -low * (1 - share)); out.push({ a, gap }); a += gap; }
    return out;
  }

  // Below 600 px there is only room for a sway, and for a smaller one once there are 7 or 8 satellites.
  const swayOf = (n) => (n > O.crowd ? O.sway / 5 : O.sway);

  // The mapper's fit (spec section 1), for every angle a satellite can reach.
  function fit(scene, spots, narrow) {
    const { P } = G, { width: W, height: H, k, hub, satellites: sats } = scene, big = 1 + O.scale;
    const ex = Math.max(0, ...sats.map((s) => s.ex)) * big, ey = Math.max(0, ...sats.map((s) => s.ey)) * big;
    const reach = narrow ? spots.flatMap((s) => [-1, -0.5, 0, 0.5, 1].map((u) => Math.sin(s.a + u * swayOf(spots.length)))) : [-1, 1];
    const lo = Math.min(0, ...reach), hi = Math.max(P.queueRho, ...reach), floor = hub.outer + 50 * k;
    let Rx = Math.max(floor, W / 2 - ex - P.pad), Ry = Math.max(floor, (H - 2 * (ey + P.captionH + P.pad)) / Math.max(1, hi - lo));
    Rx = Math.min(Rx, Ry * P.aspectMax); Ry = Math.min(Ry, Rx * P.aspectMax);
    return { x: W / 2, y: H / 2 - (hi + lo) / 2 * Ry, Rx, Ry,
      Qx: Math.max(P.queueRho * Rx, hub.outer + 14), Qy: Math.max(P.queueRho * Ry, hub.outer + 40) };
  }

  // Where an orbit is met on the way to (x, y). Moves smoothly as either end moves.
  function port(e, x, y) {
    if (!e.a) return { x: e.x, y: e.y, trim: e.r + 3 };
    const near = Math.hypot(x - e.x, y - e.y) < 1, dx = near ? Math.cos(e.tilt) : x - e.x, dy = near ? Math.sin(e.tilt) : y - e.y;
    const c = Math.cos(e.tilt), s = Math.sin(e.tilt), t = 1 / Math.hypot((dx * c + dy * s) / e.a, (dy * c - dx * s) / e.b);
    return { x: e.x + dx * t, y: e.y + dy * t, trim: 3 };
  }

  // G.chain with a bead count that holds while the link's length changes, so beads do not pop.
  function beaded(link, state, k, progress, held) {
    const L = link.length, pitch = G.P.pitch[state] * Math.max(k, 0.8), even = L / pitch, was = held && held.state === state && held.n;
    const n = was && even / was > O.recount[0] && even / was < O.recount[1] ? was : Math.max(1, Math.round(even)), q = L / (n * pitch);
    const c = G.chain({ length: n * pitch, at: (s) => link.at(s * q), span: (u, v) => link.span(u * q, v * q) }, state, { k, progress });
    return { chain: { ...c, length: L, spacing: L / n, beads: c.beads.map((b) => ({ ...b, s: b.s * q })) }, held: { state, n } };
  }

  // hold: 0 to 1, stops the turn (a satellite is focused). still: no motion, straight to the end position.
  function arrange(st, scene, { dt = 0, hold = 0, still = false } = {}) {
    const { P } = G, { width: W, height: H, k } = scene, sats = scene.satellites, n = sats.length, narrow = W < O.wide, size = `${W}x${H}`;
    const d = still ? 0 : clamp(dt, 0, O.dtMax), cut = still || st.size !== size, e = Math.exp(-O.glide * d);
    const out = { ...initial(), size, turn: (st.turn + O.turn * d * (1 - hold)) % TAU, sway: (st.sway + O.swayRate * d * (1 - hold)) % TAU };
    // Critically damped spring, solved exactly: starts and stops softly, never overshoots from rest.
    const to = (key, goal, turn) => {
      const was = cut ? null : st.at[key];
      if (!was) { out.at[key] = { p: goal, v: 0 }; return goal; }
      const c = turn ? wrap(was.p - goal) : was.p - goal, j = (was.v + O.glide * c) * d;
      out.at[key] = { p: goal + (c + j) * e, v: (was.v - O.glide * j) * e };
      return out.at[key].p;
    };
    const spots = slots(Math.max(1, n), O.share[!narrow ? 0 : n > O.crowd ? 2 : 1]), goal = fit(scene, spots, narrow), f = {};
    for (const key of Object.keys(goal)) f[key] = to("fit " + key, goal[key]);
    const spin = narrow ? swayOf(n) * Math.sin(out.sway) : out.turn, hub = { ...scene.hub, x: f.x, y: f.y };

    const satellites = sats.map((s, i) => {
      const id = s.id, a = to("sat " + id, spots[i].a, true) + spin;
      const z = n > 1 ? Math.sin(a) : 0, m = 1 + O.scale * z, x = f.x + f.Rx * Math.cos(a), y = f.y + f.Ry * Math.sin(a);
      const box = { ex: to("ex " + id, s.ex) * m, ey: to("ey " + id, s.ey) * m };
      const seen = out.seen[id] = cut ? 1 : Math.min(1, (st.seen[id] || 0) + d / O.appear);
      // Captions change sides by fading out and in. With a sway, the slot decides, so they stay put.
      const was = cut ? null : st.side[id], height = Math.sin(narrow ? spots[i].a : a);
      const up = height < O.above + (was ? (was.up ? O.slack : -O.slack) : 0), v = was ? clamp(was.v + (up ? d : -d) / O.flip, 0, 1) : up ? 1 : 0;
      out.side[id] = { up, v };
      const above = v > 0.5, at = (p) => ({ ...p, x: x + (p.x - s.x) * m, y: y + (p.y - s.y) * m });
      return { ...s, ...box, x, y, z, r: s.r * m, depthOp: (1 - O.fade[narrow ? 1 : 0] * (1 - z) / 2) * seen, captionFade: Math.abs(2 * v - 1) * seen,
        caption: { x, y: above ? y - box.ey - P.captionH + 10 : y + box.ey + 18, above },
        loops: s.loops.map((l) => ({ ...l, x, y, a: l.a * m, b: l.b * m, orb: at(l.orb) })) };
    });
    const links = satellites.map((s) => {
      const link = G.arcLink(hub, s, P.sagHub, hub.outer + 3, s.r + 5), key = "hub " + s.id;
      const b = beaded(link, s.state, k, s.cool ? s.cool.progress : 0, cut ? null : st.count[key]);
      out.count[key] = b.held;
      return { id: s.id, ...b.chain };
    });
    const count = scene.queue.length, gaps = spots.length; // The gaps the mapper picks (section 5).
    const queue = scene.queue.map((q, j) => {
      const g = (j + Math.floor(gaps / 2)) % gaps, inGap = Math.ceil((count - j % gaps) / gaps);
      const a = to("wait " + q.id, spots[g].a + spots[g].gap * (Math.floor(j / gaps) + 1) / (inGap + 1), true);
      return { ...q, x: f.x + f.Qx * Math.cos(a + spin), y: f.y + f.Qy * Math.sin(a + spin) };
    });
    const ends = new Map([...satellites.flatMap((s) => s.loops), ...queue].map((e) => [e.id, e]));
    const edges = scene.edges.map((e) => {
      const A = ends.get(e.from), B = ends.get(e.to), p = port(A, B.x, B.y), q = port(B, A.x, A.y), key = `${e.from} ${e.to}`;
      const dx = q.x - p.x, dy = q.y - p.y, c = Math.hypot(dx, dy) || 1e-6;
      // Bow away from the hub, but only change sides once the other side is clearly right.
      const lean = (dx * ((p.y + q.y) / 2 - f.y) - dy * ((p.x + q.x) / 2 - f.x)) / (c * f.Ry), was = cut ? null : st.bow[key];
      const side = was && Math.abs(lean) < 0.12 ? was : lean >= 0 ? 1 : -1, sag = to("sag " + key, side * P.sagDep);
      out.bow[key] = side;
      const trim = Math.min(1, c / 3 / Math.max(p.trim, q.trim));
      const b = beaded(G.arcLink(p, q, sag, p.trim * trim, q.trim * trim), e.state, k, 0, cut ? null : st.count[key]);
      out.count[key] = b.held;
      return { from: e.from, to: e.to, ...b.chain };
    });
    return { state: out, scene: { ...scene, ...{ Rx: f.Rx, Ry: f.Ry, Qx: f.Qx, Qy: f.Qy }, guide: null, hub, satellites, links, queue, edges } };
  }

  const api = { O, initial, slots, arrange };
  if (node) module.exports = api; else root.OrbitalOrbit = api;
})(typeof window !== "undefined" ? window : globalThis);
