// Draws one frame of the Stage map from a scene that map-view.js keeps.
(function (root) {
  const P = root.MapPhysics, L = root.MapLight, TAU = P.TAU, ORB_R = P.ORB_R, HUB_R = P.HUB_R;
  const { rgb, mix, dot, glow } = L;
  const FONT = "system-ui,-apple-system,'Segoe UI',sans-serif";

  function text(g, str, x, y, size, fill) { g.fillStyle = fill; g.font = `600 ${size}px ${FONT}`; g.textAlign = "center"; g.fillText(str, x, y); }

  // A name on a line that leads back to its orb: the same callout for every orb.
  function callout(g, x, y, r, side, title, note, noteColor) {
    g.font = `600 13px ${FONT}`;
    const w = Math.max(g.measureText(title).width, note ? g.measureText(note).width * .85 : 0, 56) + 12;
    const sx = x + side * (r * .87 + 3), sy = y - r * .5 - 2, kx = x + side * 36, ky = y - 30;
    g.fillStyle = "rgba(13,11,9,.75)"; g.fillRect(side > 0 ? kx + 3 : kx - w - 3, ky - 18, w, 16);
    g.strokeStyle = "rgba(236,206,156,.95)"; g.lineWidth = 1.4; g.beginPath(); g.moveTo(sx, sy); g.lineTo(kx, ky); g.lineTo(kx + side * (w + 4), ky); g.stroke();
    const mid = kx + side * (w / 2 + 3);
    text(g, title, mid, ky - 5, 13, "#eee6d8");
    if (note) text(g, note, mid, ky + 14, 11, noteColor);
  }
  function badge(g, x, y, r, side, count) {
    if (!count) return;
    dot(g, x + side * r * .8, y - r * .9, 9, "#ff6b5e"); text(g, String(count), x + side * r * .8, y - r * .9 + 4, 11, "#0c0a09");
  }

  // Around a cloud model: three dots that keep their path while the orb swells. No measured rate: they hold still.
  function orbit(g, n, front, scene) {
    for (let i = 0; i < 3; i++) {
      const a = n.orbit + i * TAU / 3, depth = Math.sin(a);
      if ((depth > 0) !== front) continue;
      const ripple = scene.still ? 0 : Math.sin(scene.time * 9 + i * 2) * n.glow;
      const x = n.x + Math.cos(a) * 40, y = n.y + depth * 14 - Math.cos(a) * 8 + ripple * 1.6;
      dot(g, x, y, 3 + depth * 1.1 + ripple * .5, rgb([238, 230, 216], (.65 + depth * .3) * (n.dim ? .4 : 1)));
    }
  }

  // Around a PC: the dots of orbital-cloud.js, so their number and speed follow its writing speed.
  function particles(g, n, front, color) {
    for (const p of n.dots) if ((p.z > 0) === front) dot(g, n.x + p.x, n.y + p.y, p.r * 1.5, rgb(color, p.op));
  }

  // A cloud model finished: its average speed in particles leaves as one ring, hangs, then fades.
  const BURST = { grow: 2, hang: 1.2, fade: 1.4 };
  function burst(g, n, age) {
    if (age < 0 || age >= BURST.hang + BURST.fade) return;
    const out = 1 - Math.pow(1 - Math.min(1, age / BURST.grow), 3), R = ORB_R + 6 + 84 * out;
    const fade = age < BURST.hang ? 1 : Math.pow(1 - (age - BURST.hang) / BURST.fade, 1.4), flash = 1 - age / .6;
    if (flash > 0) glow(g, n.x, n.y, ORB_R * 3.2, [255, 226, 180], .45 * flash);
    g.lineWidth = 1 + 2.5 * (1 - out); g.strokeStyle = rgb([255, 214, 160], .7 * fade);
    g.beginPath(); g.ellipse(n.x, n.y, R, R * .82, 0, 0, TAU); g.stroke();
    for (let i = 0; i < n.burstCount; i++) {
      const t = i / n.burstCount * TAU + (i % 3) * .05, reach = R * (1 + ((i * 7) % 5 - 2) * .035), tail = 4 + 14 * (1 - out);
      const c = Math.cos(t), s = Math.sin(t) * .82;
      g.strokeStyle = rgb([255, 222, 176], .5 * fade); g.lineWidth = 1.2; g.beginPath();
      g.moveTo(n.x + c * (reach - tail), n.y + s * (reach - tail)); g.lineTo(n.x + c * reach, n.y + s * reach); g.stroke();
      dot(g, n.x + c * reach, n.y + s * reach, 1 + 1.8 * fade, rgb([255, 236, 208], fade));
    }
  }

  function node(g, n, scene) {
    const age = scene.time - n.hit, knock = !scene.still && age < .5 ? Math.sin(age * TAU * 2) * .07 * (1 - age / .5) : 0;
    const breath = scene.still ? 0 : Math.sin(scene.time * 2.4) * n.glow, r = ORB_R * (1 + .09 * breath - knock);
    const color = mix(n.dim ? [96, 88, 78] : [150, 132, 112], n.hue, n.glow * .8);
    const cloud = n.row.kind === "cloud", bright = mix([205, 192, 170], n.hue, .55);
    if (cloud) orbit(g, n, false, scene); else particles(g, n, false, bright);
    if (n.glow > .02) glow(g, n.x, n.y, r * 2.4, color, .14 * n.glow);
    dot(g, n.x, n.y, r, rgb(mix([22, 19, 15], n.hue, n.glow * .22)));
    g.strokeStyle = rgb(color); g.lineWidth = 2.5; g.setLineDash(n.dim ? [3, 4] : []);
    g.beginPath(); g.arc(n.x, n.y, r, 0, TAU); g.stroke(); g.setLineDash([]);
    if (!scene.still) L.impact(g, n, r, age, n.sending);
    if (cloud) orbit(g, n, true, scene); else particles(g, n, true, bright);
    if (!scene.still) burst(g, n, scene.time - n.done);
    callout(g, n.x, n.y, r, n.side, n.name, n.note, n.glow > .3 ? rgb(n.hue) : "#b5a996");
    badge(g, n.x, n.y, ORB_R, -n.side, n.badge);
  }

  function comet(g, n, k, dir, color) {
    for (let i = 7; i >= 0; i--) {
      const q = k - dir * i * .02;
      if (q < 0 || q > 1) continue;
      const [x, y] = P.along(n, q); dot(g, x, y, 2.2 * (1 - i / 10), rgb(color, .45 - i * .055));
    }
    if (k >= 0 && k <= 1) { const [x, y] = P.along(n, k); glow(g, x, y, 9, color, .14); }
  }
  function chainOf(g, n, scene) {
    for (let k = 0; k <= 1.001; k += 1 / 26) { const [x, y] = P.along(n, k); dot(g, x, y, 1.5, `rgba(205,187,159,${n.dim ? .25 : .75})`); }
    const age = scene.time - n.hit;
    if (scene.still) return;
    for (let i = 0; i < 3; i++) {
      if (!n.sending) comet(g, n, age + L.GATHER - i * .22, 1, [214, 180, 128]);       // Lands as the glow starts.
      else comet(g, n, 1 - (age - L.GATHER - i * .18) / .95, -1, [160, 196, 200]);
    }
  }

  function draw(g, scene) {
    const { cam, w, h, dpr } = scene;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    // Stars move half as much as the map, which reads as distance.
    for (const [x, y, r, a] of scene.stars) dot(g, w / 2 + (x - cam.x * .5) * (.5 + cam.z * .5), h / 2 + (y - cam.y * .5) * (.5 + cam.z * .5), r, `rgba(201,161,131,${a})`);
    g.translate(w / 2, h / 2); g.scale(cam.z, cam.z); g.translate(-cam.x, -cam.y);
    for (const s of scene.strands) {
      const a = s.a + s.off, c = Math.cos(a), k = Math.sin(a), r0 = HUB_R + 20, r1 = r0 + s.len * (1 + s.grow * .35), al = Math.min(.85, s.op + s.grow * .3);
      const f = g.createLinearGradient(c * r0, k * r0, c * r1, k * r1); f.addColorStop(0, `rgba(240,205,150,${al})`); f.addColorStop(1, "rgba(200,170,130,0)");
      g.strokeStyle = f; g.lineWidth = s.w * (1 + Math.max(0, k) * .5); g.beginPath(); g.moveTo(c * r0, k * r0); g.lineTo(c * r1, k * r1); g.stroke();
    }
    for (const n of scene.nodes) chainOf(g, n, scene);
    const hub = scene.hub, drawHub = () => {
      L.hub(g, { breath: scene.still ? 0 : Math.sin(scene.time * 2.4) * hub.glow, glow: hub.glow, turn: hub.turn, lit: hub.lit, spin: scene.still ? 0 : scene.time * .35, sphere: scene.sphere });
      callout(g, 0, 0, HUB_R, 1, "Agent Coordinator", "", "");
      badge(g, 0, 0, HUB_R, -1, hub.badge);
    };
    // Lower things are nearer to the viewer, so they are drawn last.
    [...scene.nodes, hub].sort((a, b) => a.y - b.y).forEach((o) => (o === hub ? drawHub() : node(g, o, scene)));
  }

  root.MapDraw = { draw };
})(window);
