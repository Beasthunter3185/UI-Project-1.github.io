// State -> geometry for the orbital view. Pure: no DOM, no Date.now(), no Math.random().
// The same (input, view) always gives the same scene. Formulas: orbital-spec.md.
// Units are CSS px and radians; y points down, so angles grow clockwise on screen.
(function (root) {
  const TAU = Math.PI * 2, RAD = Math.PI / 180;
  const STAGES = ["FAN_OUT", "ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"];
  const TIERS = ["local-heavy", "free-cloud", "local-light"];
  const P = Object.freeze({
    base: 760, kMin: 0.62, kMax: 1.25, aspectMax: 1.3, pad: 12, lineH: 14, captionH: 48,
    core: 34, ringStep: 9,
    rings: { IDLE: [1, 1], GATED: [2, 0.78], RUNNING: [6, 0.88], BLOCKED: [12, 0.5] }, // [segments, duty]
    satR0: 16, weight: { "local-heavy": 3.5, "free-cloud": 1.56, "local-light": 1 },
    heavyVramMb: 8192, maxSats: 8, maxLoops: 4,
    orbitGap: 40, orbitStep: 14, incline: 68 * RAD, tiltAmp: 18 * RAD, tiltBias: -6 * RAD,
    queueRho: 0.58, queueR: 6,
    wMax: TAU / 12, s0: 10, sMax: 200, tailSec: 2.4, windowSec: 30, dtMax: 0.1, flowPx: 14,
    sagHub: 0.08, sagDep: 0.16, sagMin: 0.02, sagMax: 0.35,
    pitch: { active: 13, idle: 20, cooldown: 16, offline: 20, blocked: 16, satisfied: 14, waiting: 14 },
    breakFrac: 0.3, coolBase: 30, coolCap: 900,
  });
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const mod = (x, m) => ((x % m) + m) % m;

  // --- rates -----------------------------------------------------------------
  // samples: [{t0, t1, tokens}], one per finished generation. null = nothing measured.
  function rollingTps(samples, now, windowSec = P.windowSec) {
    if (!samples || !samples.length) return null;
    let sum = 0;
    for (const { t0, t1, tokens } of samples) {
      const overlap = Math.min(t1, now) - Math.max(t0, now - windowSec);
      if (overlap > 0 && t1 > t0) sum += tokens * overlap / (t1 - t0);
    }
    return sum / windowSec;
  }

  function omega(tps) { // rad/s, log-compressed; unknown or zero means standing still.
    if (!(tps > 0)) return 0;
    return P.wMax * Math.min(1, Math.log2(1 + tps / P.s0) / Math.log2(1 + P.sMax / P.s0));
  }

  // --- curves ----------------------------------------------------------------
  function ellipsePoint(e, th) {
    const x = e.a * Math.cos(th), y = e.b * Math.sin(th), c = Math.cos(e.tilt), s = Math.sin(e.tilt);
    return { x: e.x + x * c - y * s, y: e.y + x * s + y * c };
  }
  const extentX = (e) => Math.hypot(e.a * Math.cos(e.tilt), e.b * Math.sin(e.tilt));
  const extentY = (e) => Math.hypot(e.a * Math.sin(e.tilt), e.b * Math.cos(e.tilt));

  // Circular arc A->B with sagitta |sag|*chord, trimmed by straight-line distance at each end.
  function arcLink(A, B, sag, trimA = 0, trimB = 0) {
    const dx = B.x - A.x, dy = B.y - A.y, c = Math.hypot(dx, dy) || 1e-6;
    const sign = sag < 0 ? -1 : 1, h = clamp(Math.abs(sag), P.sagMin, P.sagMax) * c;
    const R = (c * c / 4 + h * h) / (2 * h), nx = -dy / c * sign, ny = dx / c * sign;
    const cx = (A.x + B.x) / 2 + nx * (h - R), cy = (A.y + B.y) / 2 + ny * (h - R);
    const full = R * 4 * Math.atan(2 * h / c), cut = (d) => 2 * R * Math.asin(clamp(d / (2 * R), 0, 1));
    const s0 = Math.min(cut(trimA), full / 2), s1 = Math.max(full - cut(trimB), full / 2);
    const a0 = Math.atan2(A.y - cy, A.x - cx), dir = -sign;
    const at = (s) => { // s: arc length from the trimmed start
      const t = a0 + dir * (s0 + s) / R;
      return { x: cx + R * Math.cos(t), y: cy + R * Math.sin(t), angle: t + dir * Math.PI / 2 };
    };
    const span = (u, v) => ({ cx, cy, r: R, a0: a0 + dir * (s0 + u) / R, a1: a0 + dir * (s0 + v) / R });
    return { length: s1 - s0, at, span };
  }

  // Beads at s_i = d*(i + f), d = L/n: exactly equal arc-length spacing.
  function chain(link, state, { k = 1, flow = 0, progress = 0 } = {}) {
    const L = link.length, n = Math.max(1, Math.round(L / (P.pitch[state] * Math.max(k, 0.8)))), d = L / n;
    const f = state === "active" ? mod(flow / d + 0.5, 1) : 0.5;
    const broken = state === "offline", g0 = L * (1 - P.breakFrac) / 2, g1 = L - g0;
    const beads = [];
    for (let i = 0; i < n; i++) {
      const s = d * (i + f);
      if (broken && s > g0 && s < g1) continue;
      const filled = state === "active" || state === "satisfied" || (state === "cooldown" && (i + 1) / n <= progress);
      beads.push({ ...link.at(s), s, shape: state === "blocked" ? "bar" : filled ? "dot" : "ring" });
    }
    return { state, length: L, spacing: d, beads, mid: link.at(L / 2), tip: link.at(L),
             arcs: broken ? [link.span(0, g0), link.span(g1, L)] : [link.span(0, L)] };
  }

  // --- state derivation (API shapes in, enums out) -----------------------------
  function hubState(run, items) {
    if (run && run.stage === "BLOCKED") return "BLOCKED";
    const gated = (items || []).some((i) => i.trigger === "schema_needs_approval" && i.status === "open"
      && (!run || i.run_id === run.run_id));
    return gated ? "GATED" : run && run.status === "running" ? "RUNNING" : "IDLE";
  }

  function hubRings(state, stage, r0, k) {
    return Object.entries(P.rings).map(([name, [n, duty]], i) => {
      const lit = name !== state ? 0 : name === "RUNNING" ? STAGES.indexOf(stage) + 1 : n;
      return { name, active: name === state, r: r0 + P.ringStep * (i + 1) * k,
        segments: Array.from({ length: n }, (_, j) => {
          const a0 = -Math.PI / 2 + TAU * (j + (1 - duty) / 2) / n;
          return { a0, a1: a0 + TAU * duty / n, lit: j < lit };
        }) };
    });
  }

  function subLoops(run, schema) {
    const tasks = (run && run.tasks) || [], byId = new Map(tasks.map((t) => [t.task_id, t])), out = new Map();
    const get = (id) => out.get(id) || out.set(id, { id, tasks: [], deps: [] }).get(id);
    for (const s of (schema && schema.sub_loops) || []) get(s.sub_loop_id).deps = s.depends_on || [];
    for (const t of tasks) { // A review without its own sub_loop_id belongs to its parent's.
      const p = t.payload || {}, parent = byId.get(t.parent_task_id);
      const loop = get(p.sub_loop_id || (parent && parent.payload && parent.payload.sub_loop_id) || "main");
      loop.tasks.push(t);
      if (p.depends_on) loop.deps = p.depends_on;
    }
    return [...out.values()].map(({ id, tasks: ts, deps }) => {
      const has = (s) => ts.some((t) => t.status === s);
      const state = has("failed") ? "blocked" : has("leased") ? "active"
        : ts.length && ts.every((t) => t.status === "done") ? "done" : "queued";
      const order = ts.slice().sort((a, b) => (b.claimed_at || 0) - (a.claimed_at || 0));
      const t = ts.find((x) => x.status === "failed") || ts.find((x) => x.status === "leased") || order[0];
      return { id, deps, state, host: (t && (t.provider_id || t.claimed_by)) || null };
    });
  }

  function satellites(input) {
    const lim = new Map(((input.limits && input.limits.providers) || []).map((p) => [p.provider_id, p]));
    const local = (input.nodes || []).filter((n) => n.node_id !== "coordinator-cloud").map((n) => ({
      id: n.node_id, label: n.node_id, online: !!n.online, enabled: !!n.compute_enabled, cool: null,
      tier: (n.vram_mb || 0) >= P.heavyVramMb ? "local-heavy" : "local-light" }));
    const cloud = (input.providers || []).filter((p) => p.enabled).map((p) => {
      const l = lim.get(p.provider_id) || {}, left = l.cooldown_until ? l.cooldown_until - input.now : 0;
      const total = Math.min(P.coolCap, P.coolBase * 2 ** Math.max(0, (l.consecutive_429 || 1) - 1));
      const cool = left > 0 ? { left, progress: clamp(1 - left / total, 0, 1) }
        : l.rpm && l.requests_in_window >= l.rpm ? { left: null, progress: 0 } : null;
      return { id: p.provider_id, label: p.label, online: true, enabled: true, cool, tier: "free-cloud" };
    });
    return [...local, ...cloud].sort((a, b) => TIERS.indexOf(a.tier) - TIERS.indexOf(b.tier)
      || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)); // State is not a key: satellites never swap places.
  }

  function statusText(sat, tps) {
    if (sat.state === "cooldown") return sat.cool.left ? `429, ${Math.ceil(sat.cool.left)} s left` : "at rpm limit";
    if (sat.state === "active") return tps == null ? "active, tok/s n/a" : `active, ${tps.toFixed(tps < 10 ? 1 : 0)} tok/s`;
    return sat.state === "idle" && !sat.enabled ? "compute off" : sat.state;
  }

  // --- the mapper --------------------------------------------------------------
  function mapState(input, view) {
    const { width: W, height: H, reducedMotion = false } = view, clock = view.clock || { flow: 0, theta: {} };
    const k = clamp(Math.min(W, H) / P.base, P.kMin, P.kMax);
    const loops = subLoops(input.run, input.schema), all = satellites(input), sats = all.slice(0, P.maxSats);
    const phi = sats.map((_, i) => -Math.PI / 2 + TAU * i / sats.length);
    sats.forEach((s, i) => {
      s.r = P.satR0 * Math.sqrt(P.weight[s.tier]) * k;
      s.all = loops.filter((l) => l.host === s.id);
      s.tilt = P.tiltAmp * Math.cos(phi[i]) + P.tiltBias;
      s.state = !s.online ? "offline" : s.all.some((l) => l.state === "blocked") ? "blocked" : s.cool ? "cooldown"
        : s.all.some((l) => l.state === "active") ? "active" : "idle";
      s.loops = s.all.slice(0, P.maxLoops).map((l, j) => {
        const a = s.r + (P.orbitGap + P.orbitStep * j) * k;
        return { ...l, x: 0, y: 0, a, b: a * Math.cos(P.incline), tilt: s.tilt };
      });
      const outer = s.loops[s.loops.length - 1];
      s.ex = Math.max(s.r, outer ? extentX(outer) : 0); s.ey = Math.max(s.r, outer ? extentY(outer) : 0);
    });
    // Fit the satellite ellipse: Rx, Ry are the largest that keep orbits and captions inside.
    const hubR = (P.core + P.ringStep * 4) * k + 4, ex = Math.max(0, ...sats.map((s) => s.ex)), ey = Math.max(0, ...sats.map((s) => s.ey));
    const lo = Math.min(0, ...phi.map(Math.sin)), hi = Math.max(P.queueRho, ...phi.map(Math.sin)), floor = hubR + 50 * k;
    let Rx = Math.max(floor, W / 2 - ex - P.pad), Ry = Math.max(floor, (H - 2 * (ey + P.captionH + P.pad)) / Math.max(1, hi - lo));
    Rx = Math.min(Rx, Ry * P.aspectMax); Ry = Math.min(Ry, Rx * P.aspectMax);
    const C = { x: W / 2, y: H / 2 - (hi + lo) / 2 * Ry };
    const state = hubState(input.run, input.actionItems), stage = input.run ? input.run.stage : null;
    const hub = { ...C, state, stage, core: P.core * k, outer: hubR, rings: hubRings(state, stage, P.core * k, k) };

    const anchors = new Map(), links = [];
    sats.forEach((s, i) => {
      s.x = C.x + Rx * Math.cos(phi[i]); s.y = C.y + Ry * Math.sin(phi[i]);
      s.tps = input.tps && input.tps[s.id] != null ? input.tps[s.id] : null;
      s.text = statusText(s, s.tps);
      const above = Math.sin(phi[i]) < -0.25;
      s.caption = { x: s.x, y: above ? s.y - s.ey - P.captionH + 10 : s.y + s.ey + 18, above };
      s.loops.forEach((l, j) => {
        Object.assign(l, { x: s.x, y: s.y });
        l.omega = s.state === "active" && l.state === "active" ? omega(s.tps) : 0;
        l.theta = clock.theta[l.id] != null ? clock.theta[l.id] : mod(0.7 + 2.39996 * (i + j), TAU);
        l.orb = { ...ellipsePoint(l, l.theta), front: Math.sin(l.theta) >= 0, tail: l.omega * P.tailSec };
        anchors.set(l.id, { loop: l, host: s.id, ports: [ellipsePoint(l, 0), ellipsePoint(l, Math.PI)], trim: 3 });
      });
      links.push({ id: s.id, ...chain(arcLink(C, s, P.sagHub, hubR + 3, s.r + 5), s.state,
        { k, flow: reducedMotion ? 0 : clock.flow, progress: s.cool ? s.cool.progress : 0 }) });
    });
    // Sub-loops nobody has claimed wait on the queue ring, in the gaps between chains.
    const queue = loops.filter((l) => !sats.some((s) => s.id === l.host)), gaps = Math.max(1, sats.length);
    const Qx = Math.max(P.queueRho * Rx, hubR + 14), Qy = Math.max(P.queueRho * Ry, hubR + 40); // Clear the hub label.
    queue.forEach((l, j) => {
      const g = (j + Math.floor(gaps / 2)) % gaps, inGap = Math.ceil((queue.length - j % gaps) / gaps);
      const t = -Math.PI / 2 + TAU * (g + (Math.floor(j / gaps) + 1) / (inGap + 1)) / gaps;
      Object.assign(l, { x: C.x + Qx * Math.cos(t), y: C.y + Qy * Math.sin(t), r: Math.max(5, P.queueR * k) });
      anchors.set(l.id, { loop: l, host: null, ports: [l], trim: l.r + 3 });
    });
    const edges = [];
    for (const to of loops) for (const dep of to.deps) {
      const a = anchors.get(dep), b = anchors.get(to.id);
      if (!a || !b) continue; // Hidden by an overflow cap; counted in scene.hidden.
      let best = null;
      for (const p of a.ports) for (const q of b.ports) {
        const d = Math.hypot(p.x - q.x, p.y - q.y);
        if (!best || d < best.d - 1e-6) best = { p, q, d };
      }
      const { p, q } = best, mx = (p.x + q.x) / 2 - C.x, my = (p.y + q.y) / 2 - C.y;
      const out = -(q.y - p.y) * mx + (q.x - p.x) * my >= 0 ? 1 : -1; // Bow away from the hub.
      const st = a.loop.state === "blocked" ? "blocked" : a.loop.state === "done" ? "satisfied" : "waiting";
      const trim = Math.min(1, best.d / 3 / Math.max(a.trim, b.trim));
      edges.push({ from: dep, to: to.id, ...chain(arcLink(p, q, out * P.sagDep, a.trim * trim, b.trim * trim), st, { k }) });
    }
    // Guide orbit: whole for an even count; an odd count leaves the empty bottom gap open.
    const n = sats.length, m = (n - 1) / 2;
    const guide = n < 2 ? null : n % 2 ? { a0: phi[m + 1] - TAU, a1: phi[m] } : { a0: 0, a1: TAU };
    const hidden = { satellites: all.length - sats.length, loops: sats.reduce((n, s) => n + s.all.length - s.loops.length, 0) };
    return { width: W, height: H, k, Rx, Ry, Qx, Qy, guide, reducedMotion, hub, satellites: sats, links, queue, edges, hidden };
  }

  // Integrates phase (theta += omega*dt), so a rate change never makes an orb jump.
  function advance(clock, scene, dt) {
    if (scene.reducedMotion) return clock;
    const step = clamp(dt, 0, P.dtMax), theta = {};
    for (const s of scene.satellites) for (const l of s.loops) theta[l.id] = mod(l.theta + l.omega * step, TAU);
    return { flow: clock.flow + P.flowPx * step, theta };
  }

  const api = { P, STAGES, TIERS, rollingTps, omega, ellipsePoint, arcLink, chain, hubState, hubRings, mapState, advance };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Orbital = api;
})(typeof window !== "undefined" ? window : globalThis);
