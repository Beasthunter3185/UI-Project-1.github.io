// Motion on top of a mapped scene: drift, camera, shrouds, particles. Pure: step() returns a new
// state, pose() a scene in screen px that OrbitalRender can draw. Formulas: orbital-spec.md, section 10.
(function (root) {
  const node = typeof module !== "undefined" && module.exports;
  const G = node ? require("./orbital-geometry.js") : root.Orbital;
  const K = node ? require("./orbital-chain.js") : root.OrbitalChain;
  const TAU = Math.PI * 2, GOLD = 0.6180339887;
  const M = Object.freeze({
    bobX: [[0.7, 0.31], [0.4, 0.53]], bobY: [[1.5, 0.43], [0.7, 0.71], [0.4, 1.13]], // [px, rad/s]; at most 2.83 px.
    breath: 0.02, breathRate: 0.5, ease: 5, spring: 6, zoomMin: 1.15, zoomMax: 2.6, caption: 50, dtMax: 0.1,
    shroudRate: 0.12, perSat: 24, total: 96, minLevel: 0.15, still: { cam: 0.02, zoom: 0.0005 },
  });
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const frac = (x) => x - Math.floor(x);

  const initial = () => ({ t: 0, turn: 0, still: true, cam: null, theta: {}, flow: {}, spin: {}, dot: {}, level: {}, bob: {}, focus: {}, chains: {} });

  function drift(index, t) {
    const sum = (waves, shift) => waves.reduce((v, [a, w], j) => v + a * Math.sin(w * t + TAU * frac(GOLD * (index + 1) * (j + 1) + shift)), 0);
    return { x: sum(M.bobX, 0), y: sum(M.bobY, 0.37) };
  }

  // Camera: the world point at the middle of the canvas, and the zoom. panel: px covered by the inspector.
  function target(scene, id, panel = {}) {
    const { width: W, height: H } = scene, s = scene.satellites.find((x) => x.id === id);
    if (!s) return { x: W / 2, y: H / 2, zoom: 1 };
    const right = panel.right || 0, bottom = panel.bottom || 0, room = 14 * scene.k;
    const zoom = clamp(Math.min((W - right - 24) / (2 * Math.max(s.ex, s.r + room)),
      (H - bottom - M.caption - 24) / (2 * Math.max(s.ey, s.r + room))), M.zoomMin, M.zoomMax);
    return { x: s.x + right / 2 / zoom, y: s.y + (bottom + (s.caption.above ? -M.caption : M.caption)) / 2 / zoom, zoom };
  }

  // Critically damped spring, solved exactly: stable for any dt, and no overshoot from rest.
  function springTo(cam, goal, dt) {
    const e = Math.exp(-M.spring * dt), out = { v: {} };
    for (const key of ["x", "y", "zoom"]) {
      const c = cam[key] - goal[key], v = (cam.v && cam.v[key]) || 0, j = (v + M.spring * c) * dt;
      const near = key === "zoom" ? M.still.zoom : M.still.cam, p = (c + j) * e, w = (v - M.spring * j) * e;
      const done = Math.abs(p) < near && Math.abs(w) < near;
      out[key] = done ? goal[key] : goal[key] + p; out.v[key] = done ? 0 : w;
    }
    return out;
  }

  const rateOf = (s) => (s.state === "active" ? G.omega(s.tps) : 0); // Null, zero or not working: 0.

  // One frame. `still` (reduced motion, Motion off, old data) cuts straight to the end position.
  function step(st, scene, { focus = null, panel, dt = 0, still = false } = {}) {
    const goal = target(scene, focus, panel), sats = scene.satellites;
    if (still) return { ...st, still: true, cam: { ...goal, v: {} }, level: {}, bob: {}, chains: {},
      focus: sats.some((s) => s.id === focus) ? { [focus]: 1 } : {} };
    const d = clamp(dt, 0, M.dtMax), toward = (now, to, rate = M.ease) => to + ((now || 0) - to) * Math.exp(-rate * d);
    const out = { ...st, still: false, t: st.t + d, cam: springTo(st.cam || goal, goal, d),
      theta: {}, flow: {}, spin: {}, dot: {}, level: {}, bob: {}, focus: {}, chains: {} };
    for (const s of sats) out.focus[s.id] = toward(st.focus[s.id], s.id === focus ? 1 : 0);
    out.turn = st.turn + M.shroudRate * d * (1 - depth(out));
    sats.forEach((s, i) => {
      const w = rateOf(s), id = s.id, ratio = w / G.P.wMax;
      out.flow[id] = (st.flow[id] || 0) + (w > 0 ? G.P.flowPx * d : 0); // No measured rate, no flow.
      out.spin[id] = (st.spin[id] || 0) + w * d;
      out.dot[id] = ((st.dot[id] == null ? -Math.PI / 4 : st.dot[id]) + w * d) % TAU;
      out.level[id] = toward(st.level[id], w > 0 ? Math.max(M.minLevel, ratio) : 0);
      if (out.level[id] < 0.002) out.level[id] = 0;
      out.bob[id] = toward(st.bob[id], s.state === "offline" ? 0 : 1, 1.5);
      const link = linkOf(scene, s);
      out.chains[id] = K.step(st.chains[id], link, s.state, offset(out, s, i), d);
      for (const l of s.loops) out.theta[l.id] = (l.theta + l.omega * d * (1 - out.focus[id])) % TAU;
    });
    return out;
  }

  const depth = (st) => Math.max(0, ...Object.values(st.focus));
  const linkOf = (scene, s) => G.arcLink(scene.hub, s, G.P.sagHub, scene.hub.outer + 3, s.r + 5); // Same as mapState.
  function offset(st, s, i) {
    const a = st.still ? 0 : st.bob[s.id] || 0, p = a ? drift(i, st.t) : { x: 0, y: 0 };
    return { x: p.x * a, y: p.y * a };
  }

  // Segmented arcs, 3 per ring. Decoration: always the hairline colour, never a state's.
  const shroud = (r, turn) => [0, 1, 2].map((i) => ({ r, a0: turn + TAU * i / 3, a1: turn + TAU * (i + 0.68) / 3 }));

  function swarm(s, st, per, k) {
    const n = per * (st.level[s.id] || 0), out = [];
    for (let i = 0; i < Math.ceil(n); i++) {
      const u = frac(i * GOLD + 0.2), v = frac(i * 0.7548776662), t = TAU * frac(i * GOLD) + (st.spin[s.id] || 0) * (0.9 + 0.6 * v);
      const r = s.r + (3 + 5 * u) * k; // Stays clear of the caption.
      out.push({ x: r * Math.cos(t), y: r * Math.sin(t), r: 0.9 + 0.6 * v, op: (0.45 + 0.4 * v) * Math.min(1, n - i) });
    }
    return out;
  }

  function pose(scene, st, { dots = [], shrouds = false } = {}) {
    const { width: W, height: H, k, hub } = scene, cam = st.cam || target(scene, null), z = cam.zoom, deep = depth(st);
    const at = (p, o = { x: 0, y: 0 }) => ({ ...p, x: (p.x + o.x - cam.x) * z + W / 2, y: (p.y + o.y - cam.y) * z + H / 2 });
    const arcAt = (a) => { const c = at({ x: a.cx, y: a.cy }); return { ...a, cx: c.x, cy: c.y, r: a.r * z }; };
    const off = new Map(scene.satellites.map((s, i) => [s.id, offset(st, s, i)])), host = new Map();
    const active = scene.satellites.filter((s) => st.level[s.id] > 0).length, per = Math.min(M.perSat, Math.floor(M.total / Math.max(1, active)));
    const H0 = at(hub), breath = st.still ? 1 : 1 + M.breath * Math.sin(M.breathRate * st.t);

    const satellites = scene.satellites.map((s, i) => {
      const o = off.get(s.id), f = st.focus[s.id] || 0, p = at(s, o), base = at(s), sign = s.caption.above ? -1 : 1;
      const reach = Math.max(s.ey, f * (s.r + 14 * k)) * z; // Captions follow the camera, not the drift.
      const loops = s.loops.map((l) => (host.set(l.id, o), { ...l, x: p.x, y: p.y, a: l.a * z, b: l.b * z,
        orb: { ...l.orb, ...at({ x: l.orb.x, y: l.orb.y }, o), tail: l.orb.tail * (1 - f) } }));
      const w = rateOf(s), a = st.dot[s.id] == null ? -Math.PI / 4 : st.dot[s.id], rd = (s.r + 9 * k) * z;
      return { ...p, r: s.r * z, ex: s.ex * z, ey: s.ey * z, loops, loopOp: 1 - 0.65 * f, captionOp: f + (1 - f) * (1 - deep),
        caption: { ...s.caption, x: base.x, y: base.y + sign * reach + (s.caption.above ? 10 - G.P.captionH : 18) },
        shroud: shrouds ? shroud((s.r + 3.5 * k) * z, (i % 2 ? -1 : 1) * st.turn + i) : [],
        swarm: deep > 0.99 ? [] : swarm(s, st, per, k).map((q) => ({ x: p.x + q.x * z, y: p.y + q.y * z, r: q.r, op: q.op * (1 - deep) })),
        dot: f > 0.01 && s.state !== "offline" ? { x: p.x + rd * Math.cos(a), y: p.y + rd * Math.sin(a), ring: rd, op: f, angle: a, tail: w * 1.2 } : null };
    });
    const links = scene.links.map((l) => {
      const c = st.still ? null : st.chains[l.id];
      if (!c) return { ...l, arcs: l.arcs.map(arcAt), beads: l.beads.map((b) => at(b)) };
      const laid = K.lay(c, l, st.flow[l.id] || 0);
      return { ...laid, paths: laid.paths.map((path) => path.map((p) => at(p))), beads: laid.beads.map((b) => at(b)) };
    });
    const edges = scene.edges.map((e) => { // Dependency arcs stretch between orbits that drift apart.
      const zero = { x: 0, y: 0 }, a = host.get(e.from) || zero, b = host.get(e.to) || zero;
      const mix = (u) => ({ x: a.x + (b.x - a.x) * u, y: a.y + (b.y - a.y) * u }), arc = e.arcs[0];
      const path = Array.from({ length: 25 }, (_, i) => {
        const t = arc.a0 + (arc.a1 - arc.a0) * i / 24;
        return at({ x: arc.cx + arc.r * Math.cos(t), y: arc.cy + arc.r * Math.sin(t) }, mix(i / 24));
      });
      return { ...e, paths: [path], beads: e.beads.map((q) => at(q, mix(q.s / e.length))), tip: at(e.tip, b) };
    });
    return { ...scene, Rx: scene.Rx * z, Ry: scene.Ry * z, Qx: scene.Qx * z, Qy: scene.Qy * z, satellites, links, edges,
      hub: { ...H0, core: hub.core * z, outer: hub.outer * z, rings: hub.rings.map((r) => ({ ...r, r: r.r * z })),
        shroud: shrouds ? shroud((hub.outer + 5 * k) * z, -st.turn) : [] },
      queue: scene.queue.map((q) => ({ ...at(q), r: q.r * z, captionOp: 1 - deep })),
      dots: dots.map((d) => at({ ...d, x: hub.x + (d.x - hub.x) * breath, y: hub.y + (d.y - hub.y) * breath })) };
  }

  // What a click at (x, y) lands on in a posed scene. At least a 44 px target.
  function hit(posed, x, y) {
    let best = null;
    for (const s of posed.satellites) {
      const d = Math.hypot(s.x - x, s.y - y);
      if (d <= Math.max(22, s.r + 4) && (!best || d < best.d)) best = { id: s.id, d };
    }
    return best && best.id;
  }

  const api = { M, initial, drift, target, springTo, step, pose, hit, depth };
  if (node) module.exports = api; else root.OrbitalMotion = api;
})(typeof window !== "undefined" ? window : globalThis);
