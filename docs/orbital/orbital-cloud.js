// The dots around a satellite: about one per measured token/sec. Pure. They follow the highest rate
// measured in the last 30 s, so a handoff between calls does not empty the cloud; after that, number and
// speed fade together. Decoration for the eye: every label comes from the API, never from here.
// Constants: orbital-spec.md, section 12.
(function (root) {
  const node = typeof module !== "undefined" && module.exports;
  const G = node ? require("./orbital-geometry.js") : root.Orbital;
  const TAU = Math.PI * 2, GOLD = 0.6180339887;
  const C = Object.freeze({ wide: 600, big: { per: 48, total: 120, rate: 1 }, small: { per: 24, total: 60, rate: 0.5 },
    hold: 30, decay: 20, up: 12, down: 6, gone: 3, ramp: 0.6, ease: 1.5, dtMax: 0.05, gap: 2, coast: 0.8 });
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const frac = (x) => x - Math.floor(x);
  const fresh = () => ({ seen: [], last: null, tps: 0, held: 0, on: 0, alpha: [], w: 0, ang: 0, glow: 1 });

  const initial = () => ({ now: null, sats: {} });

  // A reading counts while the satellite works, or when it went up: the server's rate only rises when a
  // call finishes, and otherwise slides to zero as that call leaves its 30 s window.
  function listen(c, s, at) {
    const tps = s.tps > 0 ? s.tps : 0, tail = c.seen[c.seen.length - 1];
    const counts = tps > 0 && (s.state === "active" || tps > c.tps + 1e-9), known = tail && tail.at >= at;
    const seen = counts && !known ? [...c.seen, { at, tps }] : counts && tps > tail.tps ? [...c.seen.slice(0, -1), { at: tail.at, tps }] : c.seen;
    return { ...c, tps, seen, last: seen.length ? seen[seen.length - 1].at : c.last, live: tps > 0 && s.state === "active" };
  }

  // now: a real clock in seconds. at: when the readings were fetched, on the same clock.
  // still (no motion allowed) leaves everything as it is; dots() is then simply not drawn.
  function step(st, scene, { now, at = now, dt = 0, still = false }) {
    if (still) return st;
    const d = clamp(dt, 0, C.dtMax), size = scene.width < C.wide ? C.small : C.big, out = { now, sats: {} };
    const away = st.now != null && now - st.now > C.gap; // A hidden tab: show the settled cloud at once.
    const cs = scene.satellites.map((s) => {
      const c = s.state === "offline" ? { ...(st.sats[s.id] || fresh()), seen: [], last: null, tps: 0, live: false } : listen(st.sats[s.id] || fresh(), s, at);
      const recent = c.seen.filter((x) => now - x.at <= C.hold);
      // Once every reading is too old, fade from the level that was held.
      const held = recent.length ? Math.max(...recent.map((x) => x.tps)) : c.held;
      const left = c.last == null ? 0 : clamp(1 - (now - c.last - C.hold) / C.decay, 0, 1);
      return { ...c, seen: recent, held: left ? held : 0, left };
    });
    const busy = cs.filter((c) => c.left > 0).length, cap = Math.min(size.per, Math.floor(size.total / Math.max(1, busy)));
    scene.satellites.forEach((s, i) => {
      const c = cs[i], full = c.held > 0 ? clamp(Math.round(c.held * size.rate), 1, cap) : 0, goal = full * c.left;
      const down = s.state === "offline" ? Math.max(C.down, size.per / C.gone) : C.down;
      const on = away ? goal : c.on < goal ? Math.min(goal, c.on + C.up * d) : Math.max(goal, c.on - down * d), shown = Math.round(on);
      const alpha = Array.from({ length: Math.max(shown, c.alpha.length) }, (_, j) => (away ? +(j < shown)
        : clamp((c.alpha[j] || 0) + (j < shown ? d : -d) / C.ramp, 0, 1)));
      while (alpha.length && !alpha[alpha.length - 1] && alpha.length > shown) alpha.pop();
      const pull = away ? 0 : Math.exp(-C.ease * d), speed = G.omega(c.held) * c.left, bright = c.live ? 1 : C.coast;
      const w = speed + (c.w - speed) * pull;
      out.sats[s.id] = { ...c, on, alpha, w, ang: c.ang + w * d, glow: bright + (c.glow - bright) * pull };
    });
    return out;
  }

  // Dots relative to the satellite's centre, each on its own tilted orbit. z > 0 is in front of it.
  function dots(st, s, k) {
    const c = st.sats[s.id];
    if (!c) return [];
    return c.alpha.map((alpha, i) => {
      const u = frac(i * 0.7548776662 + 0.2), v = frac(i * 0.5698402910 + 0.4), t = TAU * frac(i * GOLD) + c.ang * (0.85 + 0.3 * v);
      const a = s.r + (7 + 17 * u) * k, b = s.r * (0.3 + 0.6 * v), tilt = 0.24 * (u + v - 1), z = Math.sin(t);
      const x = a * Math.cos(t), y = b * z, ease = alpha * alpha * (3 - 2 * alpha);
      return { x: x * Math.cos(tilt) - y * Math.sin(tilt), y: x * Math.sin(tilt) + y * Math.cos(tilt), z,
        r: (0.9 + 0.6 * v) * (1 + 0.25 * z) * (0.4 + 0.6 * ease), op: ease * c.glow * (0.65 + 0.3 * z) };
    }).filter((p) => p.op > 0.004);
  }

  const api = { C, initial, step, dots };
  if (node) module.exports = api; else root.OrbitalCloud = api;
})(typeof window !== "undefined" ? window : globalThis);
