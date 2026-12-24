// Where the orbs sit and how their chains move. Pure: no DOM, no clock, no randomness.
(function (root) {
  const TAU = Math.PI * 2, HUB_R = 46, ORB_R = 20, SEGS = 18, LOOSE = 3;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const ease = (v, to, dt, k) => v + (to - v) * (1 - Math.exp(-dt * k));

  const orb = (id) => ({ id, x: 0, y: 0, hx: 150, hy: 0, side: 1, pinned: false, length: 187, drift: null, loose: 0, rope: null });

  // Shells, like electrons: 3 in the first, 5 in the next. A fuller shell has longer chains.
  function layout(orbs) {
    let start = 0;
    [3, 5, 8, 12].forEach((cap, shell) => {
      const mine = orbs.slice(start, start + cap); start += cap;
      mine.forEach((n, i) => {
        if (n.pinned) return;                               // Where you put it, it stays.
        n.length = 155 + shell * 140 + Math.max(0, mine.length - 1) * 16;
        const angle = -Math.PI * .62 + shell * .65 + i * TAU / Math.max(mine.length, 3);
        n.hx = Math.cos(angle) * n.length; n.hy = Math.sin(angle) * n.length;
      });
    });
  }

  // Each box covers an orb and its name, which sits on the side away from the centre.
  const boxOf = (n) => ({ cx: n.hx + n.side * 62, cy: n.hy - 8, w: 224, h: 90 });
  const FIXED = [{ cx: 0, cy: 0, w: 120, h: 120 }, { cx: 104, cy: -40, w: 140, h: 30 }];
  function separate(a, b, aOrb, bOrb, aHeld, bHeld) {
    const dx = b.cx - a.cx, dy = b.cy - a.cy, ox = (a.w + b.w) / 2 - Math.abs(dx), oy = (a.h + b.h) / 2 - Math.abs(dy);
    if (ox <= 0 || oy <= 0) return;
    const sideways = ox < oy, push = (sideways ? ox * (Math.sign(dx) || 1) : oy * (Math.sign(dy) || 1)) * .2;
    const share = aHeld || bHeld ? 1 : .5, key = sideways ? "hx" : "hy";
    if (!aHeld) aOrb[key] -= push * share;
    if (!bHeld) bOrb[key] += push * share;
  }

  // Overlaps move the resting place a little each step, so nothing bounces.
  function place(orbs, held, dt) {
    for (const n of orbs) if (Math.abs(n.hx) > 24) n.side = Math.sign(n.hx);
    orbs.forEach((a, i) => {
      for (const b of orbs.slice(i + 1)) separate(boxOf(a), boxOf(b), a, b, a === held, b === held);
      if (a !== held) for (const box of FIXED) separate(box, boxOf(a), null, a, true, false);
    });
    for (const n of orbs) {
      if (n === held) { n.x = n.hx; n.y = n.hy; continue; }
      n.loose = Math.max(0, n.loose - dt);
      if (n.drift !== null) {                               // Ease back a quarter of a stretch.
        const d = Math.hypot(n.hx, n.hy) || 1, to = ease(d, n.drift, dt, 1.3);
        n.hx *= to / d; n.hy *= to / d;
        if (n.loose === 0) n.drift = null;
      }
      const k = n.loose ? 3 : 6;
      n.x = ease(n.x, n.hx, dt, k); n.y = ease(n.y, n.hy, dt, k);
    }
  }

  function release(n) {
    const d = Math.hypot(n.hx, n.hy);
    n.loose = LOOSE; n.drift = d > n.length ? n.length + (d - n.length) * .75 : null;
  }

  // A chain is points that keep their momentum, so it trails a moving orb. `still` draws it straight.
  function rope(n, held, still) {
    const d = Math.hypot(n.x, n.y) || 1, ux = n.x / d, uy = n.y / d;
    const sx = ux * HUB_R, sy = uy * HUB_R, ex = n.x - ux * ORB_R, ey = n.y - uy * ORB_R;
    const rest = (k) => [sx + (ex - sx) * k, sy + (ey - sy) * k];
    if (!n.rope || still) {
      n.rope = Array.from({ length: SEGS + 1 }, (_, i) => { const [x, y] = rest(i / SEGS); return { x, y, px: x, py: y }; });
      return;
    }
    const loose = held ? 1 : n.loose / LOOSE, keep = .62 + .32 * loose, pull = .14 - .128 * loose;
    const seg = Math.max(2, d - HUB_R - ORB_R) * (1.004 + .07 * loose) / SEGS;
    n.rope.forEach((p, i) => {
      const [tx, ty] = rest(i / SEGS), vx = (p.x - p.px) * keep, vy = (p.y - p.py) * keep;
      p.px = p.x; p.py = p.y;
      p.x += vx + (tx - p.x) * pull; p.y += vy + (ty - p.y) * pull;
    });
    for (let it = 0; it < 8; it++) {
      Object.assign(n.rope[0], { x: sx, y: sy }); Object.assign(n.rope[SEGS], { x: ex, y: ey });
      for (let i = 0; i < SEGS; i++) {
        const a = n.rope[i], b = n.rope[i + 1], dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy);
        if (len <= seg) continue;
        const c = (len - seg) / len / 2; a.x += dx * c; a.y += dy * c; b.x -= dx * c; b.y -= dy * c;
      }
    }
    Object.assign(n.rope[0], { x: sx, y: sy }); Object.assign(n.rope[SEGS], { x: ex, y: ey });
  }

  function along(n, k) {
    const f = clamp(k, 0, 1) * SEGS, i = Math.min(SEGS - 1, f | 0), a = n.rope[i], b = n.rope[i + 1];
    return [a.x + (b.x - a.x) * (f - i), a.y + (b.y - a.y) * (f - i)];
  }

  // The camera that shows every orb and its name.
  function frameAll(orbs, w, h) {
    let x0 = -100, x1 = 180, y0 = -100, y1 = 100;
    for (const n of orbs) {
      x0 = Math.min(x0, n.x - (n.side < 0 ? 190 : 48)); x1 = Math.max(x1, n.x + (n.side > 0 ? 190 : 48));
      y0 = Math.min(y0, n.y - 52); y1 = Math.max(y1, n.y + 40);
    }
    return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: clamp(Math.min(w / (x1 - x0 + 16), h / (y1 - y0 + 16)), .2, 1.2) };
  }

  const api = { TAU, HUB_R, ORB_R, LOOSE, clamp, ease, orb, layout, place, release, rope, along, frameAll };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.MapPhysics = api;
})(typeof window !== "undefined" ? window : globalThis);
