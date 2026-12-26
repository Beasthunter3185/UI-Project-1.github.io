// The Stage map: keeps the orbs in step with the API, runs the frames and handles the pointer.
(function (root) {
  const M = root.MapModel, P = root.MapPhysics, TAU = P.TAU, { clamp, ease } = P;
  const HUES = [[198, 160, 108], [128, 170, 172], [158, 142, 180], [140, 166, 132], [178, 136, 126], [132, 150, 178], [182, 168, 116], [172, 136, 156]];
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const rnd = (a, b) => a + Math.random() * (b - a);
  const seeded = (n, make) => Array.from({ length: n }, make);
  const scene = {
    nodes: [], cam: { x: 0, y: 0, z: 1 }, w: 0, h: 0, dpr: 1, time: 0, still: false,
    hub: { x: 0, y: 0, glow: 0, until: -1, turn: 0, step: 0, lit: [], badge: 0 },
    stars: seeded(220, () => [rnd(-600, 600), rnd(-600, 600), rnd(.4, 1.2), rnd(.15, .45)]),
    sphere: seeded(260, () => { const u = rnd(-1, 1), t = rnd(0, TAU), k = Math.sqrt(1 - u * u); return [k * Math.cos(t), u, k * Math.sin(t)]; }),
    strands: seeded(280, () => ({ a: rnd(0, TAU), len: 14 + Math.pow(Math.random(), 2.4) * 190, off: 0, grow: 0, op: rnd(.14, .5), w: rnd(.5, 1.1), spin: rnd(-.025, .025) })),
  };
  let model = null, auto = true, drag = null, raf = 0, last = null, lamps = "", cloud = OrbitalCloud.initial(), ratesAt = 0;

  const on = () => !$("classic").checked;
  const isStill = () => reduced.matches || !$("motion").checked || !!App.staleSince;
  const visible = () => App.loaded && on() && !document.hidden && !$("p-stage").hidden;
  const held = () => (drag && drag.moved ? drag.node : null);
  const stored = () => { try { return JSON.parse(localStorage.getItem("acc.map") || "{}"); } catch (e) { return {}; } };
  function save() {
    const kept = Object.fromEntries(scene.nodes.filter((n) => n.pinned).map((n) => [n.id, [Math.round(n.hx), Math.round(n.hy)]]));
    try { localStorage.setItem("acc.map", JSON.stringify(kept)); } catch (e) {}
  }

  function makeOrb(row, i) {
    const n = Object.assign(P.orb(row.id), { glow: 0, pull: 0, orbit: i * 1.7, hit: -99, done: -99, burstCount: 0, dots: [], sending: false, hue: HUES[i % HUES.length] });
    const place = stored()[row.id];
    if (place) Object.assign(n, { hx: place[0], hy: place[1], pinned: true });
    return n;
  }

  function note(n, row, now) {
    const t = row.tasks[0];
    if (!t) return row.status === "idle" ? row.roles.slice(0, 2).join(", ") || "idle" : row.status;
    const since = t.claimedAt && !row.live ? ` ${Math.max(0, Math.floor(now - t.claimedAt))}s` : "";
    const live = row.live ? ` · live ${row.live.pieces}` : "";
    return `${t.role}${t.loop ? " · " + t.loop : ""}${since}${live}`;
  }
  const clockNow = () => Stage.coordinatorNow(App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000);

  // Only PCs seen lately or holding work; stage-view.js says how many are left out.
  const onStage = () => ({ ...App, nodes: Lists.splitNodes(App, App.display.stage_hours || Lists.DEFAULTS.stage_hours, clockNow()).shown });

  // Called after every poll.
  function update() {
    if (!App.loaded) return;
    const next = M.build(onStage(), providers), events = M.packets(model, next);
    model = next; ratesAt = App.limitsAt / 1000;
    const known = new Map(scene.nodes.map((n) => [n.id, n])), count = scene.nodes.length;
    scene.nodes = next.nodes.map((row, i) => known.get(row.id) || makeOrb(row, i));
    const fresh = scene.nodes.filter((n) => !known.has(n.id));
    next.nodes.forEach((row, i) => {
      const n = scene.nodes[i];
      Object.assign(n, { row, name: row.label.length > 16 ? row.label.slice(0, 15).toUpperCase() + "…" : row.label.toUpperCase(),
        dim: row.status === "offline" || row.status === "compute off", badge: (next.items[row.id] || []).length });
    });
    P.layout(scene.nodes);
    for (const n of fresh) { n.x = n.hx * .5; n.y = n.hy * .5; }
    if (fresh.length || count !== scene.nodes.length) auto = true;
    for (const e of events) {
      const n = scene.nodes.find((o) => o.id === e.id);
      if (e.type === "burst") {   // Leaves with the result, one second after the orb starts to gather it.
        n.burstCount = clamp(Math.round(n.row.average || 0), 8, 48); n.done = scene.time + MapLight.GATHER;
        continue;
      }
      n.sending = e.type === "send";
      n.hit = scene.time + (n.sending ? 0 : MapLight.GATHER);       // A packet in lands one second later.
      if (n.sending) scene.hub.until = scene.time + 3.5;
    }
    const lit = next.lamps.join();
    if (lit !== lamps) { lamps = lit; scene.hub.lit = next.lamps; scene.hub.step += Math.random() < .5 ? -1 : 1; }
    scene.hub.badge = (next.items.hub || []).length;
    $("map").setAttribute("aria-label", `Map of the coordinator and ${scene.nodes.length} node(s) or provider(s). The buttons below list them as text.`);
    if (!on()) return;
    MapSheet.refresh(model);
    redraw();
  }

  // Particles around the PCs, with the same rule as the classic view: about one per piece a second while
  // it writes, held for 30 s, then fewer and slower. Decoration only.
  function particles(dt, still) {
    const pcs = scene.nodes.filter((n) => n.row.kind === "pc"), states = { working: "active", offline: "offline" };
    const satellites = pcs.map((n) => ({ id: n.id, r: P.ORB_R, state: states[n.row.status] || "idle",
      tps: n.row.live ? n.row.live.pieces_per_sec : n.row.tps }));
    cloud = OrbitalCloud.step(cloud, { width: scene.w, satellites }, { now: performance.now() / 1000, at: ratesAt, dt, still });
    pcs.forEach((n, i) => { n.dots = still ? [] : OrbitalCloud.dots(cloud, satellites[i], 1.2); });
  }

  function step(dt, still) {
    scene.still = still;
    if (!still) scene.time += dt;
    const now = clockNow();
    for (const n of scene.nodes) {
      const age = scene.time - n.hit, inFlight = !still && age < 2.4 && age > -1.2, working = n.row.status === "working";
      n.note = note(n, n.row, now);
      n.glow = still ? +working : ease(n.glow, working && !(age < 0 && !n.sending) ? 1 : 0, dt, 4);
      n.pull = still ? +working : ease(n.pull, working || inFlight ? 1 : 0, dt, 3);
      if (!still) n.orbit += Orbital.omega(n.row.tps) * dt * 2;   // Unknown rate: no movement.
    }
    particles(dt, still);
    const hub = scene.hub;
    hub.glow = ease(hub.glow, !still && scene.time < hub.until && scene.time > hub.until - 1.6 ? 1 : 0, dt, 4);
    hub.turn = still ? hub.step * TAU / 6 : ease(hub.turn, hub.step * TAU / 6, dt, 2.6);
    if (still) for (const n of scene.nodes) n.loose = 0;
    P.place(scene.nodes, held(), still ? 1 : dt);
    for (const n of scene.nodes) P.rope(n, n === held(), still);
    if (auto && !drag) {
      const to = P.frameAll(scene.nodes, scene.w, scene.h), k = still ? 99 : 2.5;
      for (const key of ["x", "y", "z"]) scene.cam[key] = ease(scene.cam[key], to[key], still ? 1 : dt, k);
    }
    const reach = 55 * Math.PI / 180;
    for (const s of scene.strands) {
      if (!still) s.a += s.spin * dt;
      let sum = 0, weight = 0;
      for (const n of scene.nodes) {   // A strand only feels links close to it.
        const a = Math.atan2(n.y, n.x), d = Math.atan2(Math.sin(a - s.a), Math.cos(a - s.a)), near = 1 - Math.abs(d) / reach;
        if (near <= 0 || n.pull < .01) continue;
        const w = n.pull * near * near * (3 - 2 * near); sum += w * d; weight += w;
      }
      const off = weight ? (sum / Math.max(1, weight)) * .85 : 0, grow = Math.min(1, weight);
      s.off = still ? off : ease(s.off, off, dt, 3.5); s.grow = still ? grow : ease(s.grow, grow, dt, 3.5);
    }
  }

  function paint() {
    const canvas = $("map"), dpr = Math.min(devicePixelRatio || 1, 2), w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !model) return false;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    Object.assign(scene, { w, h, dpr });
    return true;
  }
  const render = () => MapDraw.draw($("map").getContext("2d"), { ...scene, stars: $("dust").checked ? scene.stars : [] });

  function frame(t) {
    raf = 0;
    const dt = last == null ? 0 : Math.min(.05, (t - last) / 1000); last = t;
    if (paint()) { step(dt, false); render(); }
    schedule();
  }
  // No frames for reduced motion, Motion off, old data, or a hidden page or tab.
  function schedule() {
    const run = visible() && !isStill();
    if (run && !raf) raf = requestAnimationFrame(frame);
    if (!run) { cancelAnimationFrame(raf); raf = 0; last = null; }
  }
  function redraw() {
    if (visible() && isStill() && paint()) { for (let i = 0; i < 12; i++) step(.1, true); render(); }
    schedule();
  }

  // While a PC is working, ask more often than the page poll so its count keeps up.
  async function livePoll() {
    if (!visible() || !model || !model.nodes.some((n) => n.kind === "pc" && n.status === "working")) return;
    const found = await api("/nodes").catch(() => null);
    if (found) ratesAt = performance.now() / 1000;
    for (const node of found || []) {
      const orbNow = scene.nodes.find((n) => n.id === node.node_id);
      if (orbNow) orbNow.row.live = node.live || null;
    }
    if (MapSheet.refresh) MapSheet.refresh(model);
    redraw();
  }

  function restore() { for (const n of scene.nodes) { n.pinned = false; n.drift = null; } P.layout(scene.nodes); auto = true; save(); redraw(); }
  function zoom(f) { auto = false; scene.cam.z = clamp(scene.cam.z * f, .2, 2.2); redraw(); }

  function initMap() {
    try { $("classic").checked = localStorage.getItem("acc.classic") === "1"; } catch (e) {}
    const canvas = $("map"), fingers = new Map();
    const local = (e) => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
    const world = ([x, y]) => [(x - scene.w / 2) / scene.cam.z + scene.cam.x, (y - scene.h / 2) / scene.cam.z + scene.cam.y];
    canvas.onpointerdown = (e) => {
      e.preventDefault(); canvas.setPointerCapture(e.pointerId);
      const p = local(e); fingers.set(e.pointerId, p);
      if (fingers.size > 1) { drag = null; return; }
      const [x, y] = world(p), node = scene.nodes.find((n) => Math.hypot(n.x - x, n.y - y) < 34) || null;
      drag = { node, hub: !node && Math.hypot(x, y) < P.HUB_R, start: p, last: p, moved: false };
    };
    canvas.onpointermove = (e) => {
      if (!fingers.has(e.pointerId)) return;
      const p = local(e), spread = () => { const v = [...fingers.values()]; return Math.hypot(v[0][0] - v[1][0], v[0][1] - v[1][1]); };
      const before = fingers.size === 2 ? spread() : 0;
      fingers.set(e.pointerId, p);
      if (fingers.size === 2) { if (before) zoom(spread() / before); return; }
      if (!drag) return;
      if (Math.hypot(p[0] - drag.start[0], p[1] - drag.start[1]) > 6) drag.moved = true;
      if (drag.moved && drag.node) {
        let [x, y] = world(p); const d = Math.hypot(x, y) || 1, min = P.HUB_R + 50;
        if (d < min) { x *= min / d; y *= min / d; }
        Object.assign(drag.node, { hx: x, hy: y, x, y, pinned: true, drift: null });
      } else if (drag.moved) { auto = false; scene.cam.x -= (p[0] - drag.last[0]) / scene.cam.z; scene.cam.y -= (p[1] - drag.last[1]) / scene.cam.z; }
      drag.last = p;
      if (isStill()) redraw();
    };
    canvas.onpointerup = canvas.onpointercancel = (e) => {
      fingers.delete(e.pointerId);
      const done = drag; drag = null;
      if (!done) return;
      if (done.moved && done.node) { P.release(done.node); save(); }
      else if (!done.moved && e.type === "pointerup" && (done.node || done.hub)) MapSheet.open(done.node ? done.node.id : "hub", model);
      redraw();
    };
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom(e.deltaY < 0 ? 1.1 : .9); }, { passive: false });
    $("mapFit").onclick = () => { auto = true; redraw(); };
    $("mapIn").onclick = () => zoom(1.25); $("mapOut").onclick = () => zoom(.8);
    $("mapRestore").onclick = restore;
    $("classic").onchange = () => { try { localStorage.setItem("acc.classic", $("classic").checked ? "1" : "0"); } catch (e) {} show(); };
    for (const name of ["motion", "dust"]) $(name).addEventListener("change", redraw);
    reduced.addEventListener("change", redraw);
    setInterval(livePoll, 2000);
    new ResizeObserver(() => redraw()).observe(canvas);
    show();
  }

  // Swaps between this map and the classic orbital view.
  function show() {
    const map = on();
    $("map").hidden = $("mapTools").hidden = !map;
    $("stage").hidden = $("shroudsLabel").hidden = map;
    if (!map) MapSheet.close(); else $("inspector").hidden = true;
    scheduleStage();
    if (map) update();
  }

  // The same orbs as text, for screen readers and for reading at a glance.
  const lines = () => (model ? model.nodes : []).map((n) => [n.id, n.label, n.kind === "pc" ? "PC" : "cloud", n.status,
    n.tasks.map((t) => `${t.role}${t.loop ? " · " + t.loop : ""}`).join(", ") || "nothing running"]);

  root.MapView = { lines, onStage, on, update, schedule, initMap, open: (id) => MapSheet.open(id, model) };
})(window);
