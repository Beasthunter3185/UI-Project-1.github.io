// Scene -> flat list of primitives -> SVG markup or Canvas 2D. Both backends draw the same
// list, so they cannot disagree. No images, filters, gradients or external fonts.
(function (root) {
  const T = Object.freeze({
    // Surfaces and type: obsidian, warm hairlines, bone and sand.
    bg: "#0c0a09", panel: "#15110e", line: "#3a2f26", orbit: "#75675a", ink: "#ece3d2", muted: "#b5a996",
    // Accents. Rose is decoration only: it never means a state.
    hub: "#d8a657", rose: "#d98f7a", brass: "#d8a657",
    // States. Checked together for colour-blind separation; see orbital-spec.md, section 8.
    active: "#7ad3df", cooldown: "#9a6a12", blocked: "#ff6b5e", idle: "#8a94a3", offline: "#5f6470",
    IDLE: "#8a94a3", GATED: "#ffd166", RUNNING: "#7ad3df", BLOCKED: "#ff6b5e",
    done: "#b5a996", satisfied: "#b5a996", waiting: "#8b7f70", queued: "#8b7f70",
    font: "system-ui, -apple-system, 'Segoe UI', sans-serif",
  });
  const TAU = Math.PI * 2;

  // Primitives: {t:"arc"} (circle or tilted ellipse, whole or part), {t:"line"},
  // {t:"path"} (open polyline), {t:"text"}.
  const arc = (x, y, a, b, o = {}) => ({ t: "arc", x, y, a, b, rot: 0, a0: 0, a1: TAU, w: 1, ...o });
  const text = (x, y, s, o = {}) => ({ t: "text", x, y, s, size: 11, fill: T.muted, anchor: "middle", weight: 400, ...o });

  function chainPrims(c, r = 2.4) {
    const color = T[c.state], look = { stroke: color, w: 1,
      op: c.state === "active" ? 0.6 : c.state === "cooldown" ? 0.8 : 0.45, dash: c.state === "cooldown" ? [2, 5] : null };
    const out = c.paths ? c.paths.map((pts) => ({ t: "path", pts, ...look })) // Set by OrbitalMotion.pose.
      : c.arcs.map((s) => arc(s.cx, s.cy, s.r, s.r, { a0: s.a0, a1: s.a1, ...look }));
    for (const b of c.beads) {
      if (b.shape === "bar") {
        const px = Math.cos(b.angle + Math.PI / 2) * 5.5, py = Math.sin(b.angle + Math.PI / 2) * 5.5;
        out.push({ t: "line", x0: b.x - px, y0: b.y - py, x1: b.x + px, y1: b.y + py, stroke: color, w: 3 });
      } else out.push(arc(b.x, b.y, r, r, b.shape === "dot" ? { fill: color } : { fill: T.bg, stroke: color, w: 1.2 }));
    }
    return out;
  }

  // Extras that only OrbitalMotion.pose adds to a scene; a plain mapped scene has none of them.
  const shroudPrims = (o) => (o.shroud || []).map((s) => arc(o.x, o.y, s.r, s.r, { a0: s.a0, a1: s.a1, stroke: T.line, w: 2 }));

  // cloud dots pass behind and in front of the satellite.
  const swarmPrims = (s, front) => (s.swarm || []).filter((p) => p.front === front).map((p) => arc(p.x, p.y, p.r, p.r, { fill: T.active, op: p.op }));

  function telemetryPrims(s) {
    const out = swarmPrims(s, true), d = s.dot;
    if (!d) return out;
    out.push(arc(s.x, s.y, d.ring, d.ring, { stroke: T.orbit, w: 1, op: 0.6 * d.op }));
    if (d.tail > 0) out.push(arc(s.x, s.y, d.ring, d.ring, { a0: d.angle - d.tail, a1: d.angle, stroke: T[s.state], w: 2.4, op: d.op }));
    out.push(arc(d.x, d.y, 5.5, 5.5, s.state === "active" ? { fill: T.ink, stroke: T.active, w: 2, op: d.op } : { fill: T.bg, stroke: T[s.state], w: 1.5, op: d.op }));
    return out;
  }

  function hubPrims(hub, label = true) {
    const out = [...shroudPrims(hub), arc(hub.x, hub.y, hub.outer, hub.outer, { fill: T.bg })];
    for (const r of hub.rings) for (const s of r.segments)
      out.push(arc(hub.x, hub.y, r.r, r.r, { a0: s.a0, a1: s.a1, stroke: s.lit ? T[r.name] : T.line, w: s.lit ? 3.5 : 1.2 }));
    out.push(arc(hub.x, hub.y, hub.core, hub.core, { fill: T.panel, stroke: T.hub, w: 2 }));
    out.push(arc(hub.x, hub.y, hub.core * 0.86, hub.core * 0.86, { stroke: T.rose, w: 0.8, op: 0.55 }));
    if (label) out.push(text(hub.x, hub.y + 4, "hub", { fill: T.hub, size: 12, weight: 600 }),
      text(hub.x, hub.y + hub.outer + 15, hub.state, { fill: T.ink, size: 12, weight: 600, halo: true }));
    return out;
  }

  function loopPrims(l, front) { // Half an orbit: the back half is drawn before the satellite.
    const c = T[l.state] || T.muted, o = l.orb, base = front ? 0 : Math.PI, out = [
      arc(l.x, l.y, l.a, l.b, { rot: l.tilt, a0: base, a1: base + Math.PI, stroke: T.orbit, w: 1.1, op: front ? 1 : 0.55 })];
    if (o.front === front) {
      if (o.tail > 0) out.push(arc(l.x, l.y, l.a, l.b, { rot: l.tilt, a0: l.theta - o.tail, a1: l.theta, stroke: c, w: 2.4 }));
      out.push(arc(o.x, o.y, 4.5, 4.5, l.state === "queued" ? { fill: T.bg, stroke: c, w: 1.5 } : { fill: c }));
    }
    return out;
  }

  function tipPrims(e) { // Two strokes: an open arrowhead at the dependent end.
    return [2.6, -2.6].map((d) => ({ t: "line", x0: e.tip.x, y0: e.tip.y, stroke: T[e.state], w: 1.4,
      x1: e.tip.x + 6 * Math.cos(e.tip.angle + d), y1: e.tip.y + 6 * Math.sin(e.tip.angle + d) }));
  }

  function bodyPrims(s) {
    const off = s.state === "offline" || !s.enabled, fade = (l, by) => (by == null || by === 1 ? l : l.map((p) => ({ ...p, op: (p.op == null ? 1 : p.op) * by })));
    const dim = (l) => fade(l, s.loopOp), far = s.depthOp != null && s.depthOp < 1; // depthOp: set by OrbitalOrbit.arrange.
    const back = [...shroudPrims(s), ...dim(s.loops.flatMap((l) => loopPrims(l, false))), ...swarmPrims(s, false)], out = [];
    out.push(arc(s.x, s.y, s.r, s.r, { fill: T.panel, stroke: T[s.state], w: 2, dash: off ? [3, 4] : null }));
    out.push(...dim(s.loops.flatMap((l) => loopPrims(l, true))), ...telemetryPrims(s));
    // A see-through orb would show what is behind it, so an opaque disc goes underneath.
    return [...fade(back, s.depthOp), ...(far ? [arc(s.x, s.y, s.r, s.r, { fill: T.bg })] : []), ...fade(out, s.depthOp)];
  }

  function captionPrims(s, W) {
    const out = [];
    if (s.captionOp < 0.02) return out;
    const names = s.loops.map((l) => l.id).join(", ");
    const lines = [s.label, s.text, names].map((v) => v.length > 24 ? v.slice(0, 23) + "\u2026" : v).filter(Boolean);
    const half = Math.max(...lines.map((v) => v.length)) * 3.2 + 6;  // Keep captions on the stage.
    const x = Math.min(W - half, Math.max(half, s.caption.x));
    const y = s.caption.y + (s.caption.above ? (3 - lines.length) * 14 : 0);
    lines.forEach((v, i) => out.push(text(x, y + i * 14, v, { size: i ? 11 : 12, weight: i ? 400 : 600, fill: i ? T.muted : T.ink, halo: true, op: s.captionOp })));
    return out;
  }

  // dots: optional output of OrbitalDust.dust, drawn behind everything.
  function primitives(scene, dots = []) {
    const { hub, links, queue, edges, width, guide } = scene;
    // Far to near, then every caption on top. A plain mapped scene has no depth and keeps its order.
    const deep = scene.satellites.some((s) => s.z != null), satellites = deep ? [...scene.satellites].sort((a, b) => a.z - b.z) : scene.satellites;
    return [
      ...dots.map((d) => arc(d.x, d.y, d.r, d.r, { fill: T[d.tone], op: Math.round(d.op * 1000) / 1000 })),
      ...(guide ? [arc(hub.x, hub.y, scene.Rx, scene.Ry, { ...guide, stroke: T.line, w: 1 })] : []),
      ...(queue.length ? [arc(hub.x, hub.y, scene.Qx, scene.Qy, { stroke: T.line, w: 1, dash: [3, 6] })] : []),
      ...edges.flatMap((c) => [...chainPrims(c, 1.7), ...(c.length > 16 ? tipPrims(c) : [])]),
      ...links.flatMap((c) => chainPrims(c)),
      ...hubPrims(hub), ...(deep ? [...satellites.flatMap(bodyPrims), ...satellites.flatMap((s) => captionPrims(s, width))]
        : satellites.flatMap((s) => [...bodyPrims(s), ...captionPrims(s, width)])),
      ...queue.flatMap((q) => [arc(q.x, q.y, q.r, q.r, { fill: T.bg, stroke: T.muted, w: 1.5 }),
        text(q.x, q.y + q.r + 14, q.id, { halo: true, op: q.captionOp })]),
    ];
  }

  const f = (n) => String(Math.round(n * 100) / 100);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  function toSVG(prims) {
    return prims.map((p) => {
      const paint = `fill="${p.fill || "none"}"` + (p.stroke ? ` stroke="${p.stroke}" stroke-width="${p.w}"` : "")
        + (p.dash ? ` stroke-dasharray="${p.dash.join(" ")}"` : "") + (p.op != null && p.op !== 1 ? ` opacity="${p.op}"` : "");
      if (p.t === "line") return `<line x1="${f(p.x0)}" y1="${f(p.y0)}" x2="${f(p.x1)}" y2="${f(p.y1)}" ${paint}/>`;
      if (p.t === "path") return `<polyline points="${p.pts.map((q) => `${f(q.x)},${f(q.y)}`).join(" ")}" ${paint}/>`;
      if (p.t === "text") return `<text x="${f(p.x)}" y="${f(p.y)}" font-size="${p.size}" font-weight="${p.weight}" text-anchor="${p.anchor}" fill="${p.fill}"`
        + (p.halo ? ` stroke="${T.bg}" stroke-width="4" paint-order="stroke" stroke-linejoin="round"` : "") + `>${esc(p.s)}</text>`;
      const deg = f(p.rot * 180 / Math.PI), rot = p.rot ? ` transform="rotate(${deg} ${f(p.x)} ${f(p.y)})"` : "";
      if (Math.abs(p.a1 - p.a0) >= TAU - 1e-9) return `<ellipse cx="${f(p.x)}" cy="${f(p.y)}" rx="${f(p.a)}" ry="${f(p.b)}" ${paint}${rot}/>`;
      const at = (th) => `${f(p.x + p.a * Math.cos(th))} ${f(p.y + p.b * Math.sin(th))}`;
      const large = Math.abs(p.a1 - p.a0) > Math.PI ? 1 : 0, sweep = p.a1 > p.a0 ? 1 : 0;
      return `<path d="M${at(p.a0)}A${f(p.a)} ${f(p.b)} 0 ${large} ${sweep} ${at(p.a1)}" ${paint}${rot}/>`;
    }).join("\n");
  }

  function drawCanvas(ctx, prims) {
    for (const p of prims) {
      ctx.globalAlpha = p.op == null ? 1 : p.op;
      ctx.setLineDash(p.dash || []); ctx.lineWidth = p.w || 1;
      if (p.t === "text") {
        ctx.font = `${p.weight} ${p.size}px ${T.font}`;
        ctx.textAlign = { middle: "center", start: "left", end: "right" }[p.anchor];
        if (p.halo) { ctx.strokeStyle = T.bg; ctx.lineWidth = 4; ctx.lineJoin = "round"; ctx.strokeText(p.s, p.x, p.y); }
        ctx.fillStyle = p.fill; ctx.fillText(p.s, p.x, p.y);
        continue;
      }
      ctx.beginPath();
      if (p.t === "path") p.pts.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y)));
      else if (p.t === "line") { ctx.moveTo(p.x0, p.y0); ctx.lineTo(p.x1, p.y1); }
      else ctx.ellipse(p.x, p.y, p.a, p.b, p.rot, p.a0, p.a1, p.a1 < p.a0);
      if (p.fill) { ctx.fillStyle = p.fill; ctx.fill(); }
      if (p.stroke) { ctx.strokeStyle = p.stroke; ctx.stroke(); }
    }
    ctx.globalAlpha = 1;
  }

  const api = { T, arc, text, chainPrims, hubPrims, primitives, toSVG, drawCanvas };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.OrbitalRender = api;
})(typeof window !== "undefined" ? window : globalThis);
