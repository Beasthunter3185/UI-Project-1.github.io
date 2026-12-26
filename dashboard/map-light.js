// Light on the map: glows, the impact on an orb, and the coordinator with its lamps.
(function (root) {
  const P = root.MapPhysics, TAU = P.TAU, HUB_R = P.HUB_R;
  const HIT = 2.4, TILT = .95, GATHER = 1;
  const LAVA = [[255, 196, 92], [255, 118, 44], [208, 62, 34]];
  const rgb = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const mix = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k);
  const dot = (g, x, y, r, fill) => { g.fillStyle = fill; g.beginPath(); g.arc(x, y, r, 0, TAU); g.fill(); };
  function glow(g, x, y, r, color, a) {
    const f = g.createRadialGradient(x, y, 0, x, y, r); f.addColorStop(0, rgb(color, a)); f.addColorStop(1, rgb(color, 0));
    const before = g.globalCompositeOperation;
    g.globalCompositeOperation = "lighter"; dot(g, x, y, r, f); g.globalCompositeOperation = before;
  }

  // Molten light wrapped round a sphere. It spreads outward on receiving and gathers in before sending.
  function impact(g, n, r, age, sending) {
    if (age < 0 || age > (sending ? GATHER + .5 : HIT)) return;
    const k = Math.min(1, age / GATHER);
    const power = sending ? (age < GATHER ? Math.pow(k, .8) : Math.max(0, 1 - (age - GATHER) / .5))
      : Math.min(1, age / .15) * Math.pow(1 - age / HIT, 1.3);
    const d = Math.hypot(n.x, n.y) || 1, ux = -n.x / d, uy = -n.y / d;   // Toward the chain's end.
    // The contact point is on the near side of a sphere; a and b span the surface around it.
    const c = [ux * Math.sin(TILT), uy * Math.sin(TILT), Math.cos(TILT)], a = [-uy, ux, 0];
    const b = [c[1] * a[2] - c[2] * a[1], c[2] * a[0] - c[0] * a[2], c[0] * a[1] - c[1] * a[0]];
    const on = (phi, t) => c.map((v, i) => v * Math.cos(phi) + (a[i] * Math.cos(t) + b[i] * Math.sin(t)) * Math.sin(phi));
    glow(g, n.x, n.y, r * 2.8, [255, 120, 50], .32 * power);
    g.save(); g.beginPath(); g.arc(n.x, n.y, r, 0, TAU); g.clip();
    g.globalCompositeOperation = "lighter"; g.lineCap = "round";
    const front = sending ? 2.7 * (1 - k * k) + .9 * (1 - k) : 2.7 * (1 - Math.pow(1 - Math.min(1, age / 1.3), 2));
    [[0, 2], [.45, 1], [.9, 0]].forEach(([behind, hue]) => {
      const phi = front - behind;
      if (phi <= .05) return;
      let last = null;
      for (let i = 0; i <= 40; i++) {
        const t = i / 40 * TAU, q = on(phi + Math.sin(t * 3 + age * 4 + hue) * .12, t);
        const here = [n.x + q[0] * r, n.y + q[1] * r, q[2]];
        if (last && here[2] > 0 && last[2] > 0) {
          const depth = here[2];                                       // Thinner and dimmer near the edge.
          for (const [w, al] of [[r * .55, .12], [r * .26, .26], [r * .09, .5]]) {
            g.lineWidth = w * (.35 + .65 * depth); g.strokeStyle = rgb(LAVA[hue], al * power * (.3 + .7 * depth));
            g.beginPath(); g.moveTo(last[0], last[1]); g.lineTo(here[0], here[1]); g.stroke();
          }
        }
        last = here;
      }
    });
    g.restore();
    glow(g, n.x + ux * r * .2, n.y + uy * r * .2 - r * .2, r * .4, [255, 240, 215], .5 * power);
    g.lineWidth = 1.5; g.strokeStyle = rgb([255, 160, 80], .7 * power);
    g.beginPath(); g.arc(n.x, n.y, r, 0, TAU); g.stroke();
    for (const late of [0, .3]) {
      const p = (age - late) / (sending ? GATHER - late : 1.6);
      if (p <= 0 || p >= 1) continue;
      const reach = sending ? (1 - p) * (1 - p) : 1 - (1 - p) * (1 - p);
      g.lineWidth = 2 * (1 - reach) + .5; g.strokeStyle = rgb([255, 170, 100], .3 * (sending ? p : 1 - p));
      g.beginPath(); g.arc(n.x, n.y, r + 34 * reach, 0, TAU); g.stroke();
    }
  }

  function oval(g, rx, ry, from, to, color, w, dash = []) {
    g.strokeStyle = color; g.lineWidth = w; g.setLineDash(dash);
    g.beginPath(); g.ellipse(0, 0, rx, ry, -.18, from, to); g.stroke(); g.setLineDash([]);
  }
  function tube(g, rx, ry, a, b, lit) {      // One curved fluorescent tube.
    g.lineCap = "round";
    if (lit) { oval(g, rx, ry, a, b, "rgba(170,222,232,.10)", 17); oval(g, rx, ry, a, b, "rgba(180,228,236,.20)", 11); }
    oval(g, rx, ry, a, b, lit ? "#a9cfd4" : "#4d483f", 6.5);
    oval(g, rx, ry, a, b, lit ? "#f2feff" : "#6a6358", 2.2);
    g.lineCap = "butt";
  }
  function lamps(g, front, turn, lit) {
    const sector = TAU / 6, rx = HUB_R + 32, ry = rx * .42, lo = front ? 0 : Math.PI, hi = lo + Math.PI;
    for (let i = 0; i < 6; i++) {
      const start = (((i * sector + turn + .09) % TAU) + TAU) % TAU, end = start + sector - .18;
      for (const shift of [0, -TAU]) {       // A lamp can straddle the front and back.
        const a = Math.max(lo, start + shift), b = Math.min(hi, end + shift);
        if (b > a + .01) tube(g, rx, ry, a, b, lit.includes(i));
      }
    }
  }

  // The coordinator: a lit sphere with a turning cloud inside and the lamp ring around it.
  function hub(g, s) {
    const r = HUB_R * (1 + .05 * s.breath);
    glow(g, 0, 0, 150 + s.glow * 25, [255, 180, 70], .2 + .12 * s.glow);
    oval(g, r + 14, (r + 14) * .55, Math.PI, TAU, "rgba(168,156,140,.6)", 1, [2, 5]); lamps(g, false, s.turn, s.lit);
    const f = g.createRadialGradient(-r * .28, -r * .38, r * .05, 0, 0, r * 1.05);
    f.addColorStop(0, rgb(mix([190, 160, 120], [245, 215, 160], s.glow))); f.addColorStop(.35, "rgb(96,72,42)"); f.addColorStop(1, "rgb(9,7,5)");
    dot(g, 0, 0, r, f);
    g.globalCompositeOperation = "lighter";
    for (const [x, y, z] of s.sphere) {
      const xx = x * Math.cos(s.spin) + z * Math.sin(s.spin), zz = z * Math.cos(s.spin) - x * Math.sin(s.spin);
      dot(g, xx * r * .9, y * r * .9, .5 + (zz + 1) * .45, rgb([255, 214, 150], .08 + (zz + 1) * .2));
    }
    g.globalCompositeOperation = "source-over";
    g.strokeStyle = "#d6a456"; g.lineWidth = 2; g.beginPath(); g.arc(0, 0, r, 0, TAU); g.stroke();
    oval(g, r + 14, (r + 14) * .55, 0, Math.PI, "rgba(200,188,170,.8)", 1.2, [2, 5]); lamps(g, true, s.turn, s.lit);
  }

  root.MapLight = { GATHER, HIT, rgb, mix, dot, glow, impact, hub };
})(window);
