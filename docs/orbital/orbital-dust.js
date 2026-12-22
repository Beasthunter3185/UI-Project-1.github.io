// Decorative dust around the hub. Pure and seeded: the same (scene, options) always gives the
// same dots. It carries no data. Formulas: orbital-spec.md, section 9.
(function (root) {
  const TAU = Math.PI * 2;
  const D = Object.freeze({ seed: 7, min: 90, max: 160, areaPerDot: 3700, spread: 0.42,
    rMin: 0.6, rMax: 2.2, opMin: 0.08, opMax: 0.18, drift: 0.012, edge: 24 });

  function mulberry32(seed) { // Small 32-bit generator, uniform in [0, 1).
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // time: seconds of motion so far. Pass a stopped clock and the dust stands still.
  function dust(scene, { seed = D.seed, time = 0 } = {}) {
    const { width: W, height: H, hub, Qx, Qy } = scene, next = mulberry32(seed), out = [];
    const n = Math.min(D.max, Math.max(D.min, Math.round(W * H / D.areaPerDot)));
    for (let i = 0; i < n; i++) {
      const u = 1 - next(), v = next(), size = next(), glow = next(), pace = next(), tone = next();
      const rho = 1 + D.spread * Math.sqrt(-2 * Math.log(u)) * Math.cos(TAU * v); // Normal, centred on the queue ring.
      const t = TAU * i * 0.6180339887 + D.drift * (0.5 + pace) * time;
      const x = hub.x + Qx * rho * Math.cos(t), y = hub.y + Qy * rho * Math.sin(t);
      const inset = Math.min(x, W - x, y, H - y); // Fades out before the edge, so nothing pops.
      if (inset <= D.rMax) continue;
      out.push({ x, y, r: D.rMin + (D.rMax - D.rMin) * size * size, tone: tone < 0.35 ? "rose" : "brass",
        op: (D.opMin + (D.opMax - D.opMin) * glow) * Math.min(1, inset / D.edge) });
    }
    return out;
  }

  const api = { D, dust };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.OrbitalDust = api;
})(typeof window !== "undefined" ? window : globalThis);
