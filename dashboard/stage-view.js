// The Stage canvas: drawing, the frame loop, click-to-focus and the text list under it.
(function (root) {
  const FRAME_MS = 30;  // About 30 frames a second is plenty for motion this slow.
  const TOGGLES = ["motion", "dust", "shrouds"];
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const changes = matchMedia("(prefers-reduced-motion: reduce)");
  let st = OrbitalMotion.initial(), orbit = OrbitalOrbit.initial(), cloud = OrbitalCloud.initial(), focusId = null, posed = null, size = "", last = null, raf = 0;

  const now = () => Stage.coordinatorNow(App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000);
  const map = (width, height) => Orbital.mapState(Stage.stageInput(MapView.onStage(), providers, now()),
    { width, height, clock: { flow: 0, theta: st.theta }, reducedMotion: reduced.matches });
  const isStill = () => reduced.matches || !$("motion").checked || !!App.staleSince;

  function panel() {  // How much of the canvas the inspector covers: a side card or a bottom strip.
    const card = $("inspector"), box = $("stageBox").getBoundingClientRect(), r = card.getBoundingClientRect();
    if (card.hidden) return {};
    return r.width < box.width - 1 ? { right: box.right - r.left } : { bottom: r.height };
  }

  function draw(dt = 0) {
    const canvas = $("stage"), box = canvas.getBoundingClientRect();
    if (!box.width || !App.loaded || MapView.on()) return;
    const dpr = Math.min(devicePixelRatio || 1, 3), w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const still = isStill(), placed = OrbitalOrbit.arrange(orbit, map(box.width, box.height), { dt, still, hold: OrbitalMotion.depth(st) });
    const scene = placed.scene;
    orbit = placed.state;
    if (size !== `${w}x${h}`) { st = { ...st, cam: null }; size = `${w}x${h}`; }  // A resize is a cut, not a flight.
    st = OrbitalMotion.step(st, scene, { focus: focusId, panel: panel(), dt, still });
    // `at` is when the rates were fetched: old readings must not look new after a hidden tab.
    cloud = OrbitalCloud.step(cloud, scene, { now: performance.now() / 1000, at: App.limitsAt / 1000, dt, still });
    const dots = $("dust").checked ? OrbitalDust.dust(scene, { time: st.t }) : [];
    posed = OrbitalMotion.pose(scene, st, { dots, shrouds: $("shrouds").checked,
      cloud: (s) => OrbitalCloud.dots(cloud, s, scene.k) });
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, box.width, box.height);
    OrbitalRender.drawCanvas(ctx, OrbitalRender.primitives(posed, posed.dots));
  }

  function frame(t) {
    raf = 0;
    if (last == null) last = t;
    else if (t - last >= FRAME_MS) { draw((t - last) / 1000); last = t; }
    schedule();
  }

  // No frames at all for reduced motion, Motion off, old data, or a hidden page or tab.
  function schedule() {
    const run = App.loaded && !MapView.on() && !isStill() && !document.hidden && !$("p-stage").hidden;
    if (run && !raf) raf = requestAnimationFrame(frame);
    if (!run) { cancelAnimationFrame(raf); raf = 0; last = null; }
  }
  const redraw = () => { draw(); schedule(); MapView.schedule(); };

  function inspect() {
    const sat = App.scene && App.scene.satellites.find((s) => s.id === focusId);
    if (!sat) focusId = null;  // It went away, or nothing is focused.
    renderInspector(sat || null, App, providers, now());
    for (const b of $("readout").querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.id === focusId);
  }

  function setFocus(id) {
    if (MapView.on()) { if (id) MapView.open(id); return; }
    const from = focusId, inside = $("inspector").contains(document.activeElement);
    focusId = id;
    inspect(); redraw();
    // Closing hides the Back button, so keyboard focus returns to the row that opened it.
    if (!id && inside) [...$("readout").querySelectorAll("button")].find((b) => b.dataset.id === from)?.focus();
  }

  function readout(scene) {
    const lines = MapView.on() ? MapView.lines() : scene.satellites.map((s) => [s.id, s.label, s.tier, s.text, s.all.map((l) => l.id).join(", ") || "no sub-loops"]);
    const { satellites, loops } = MapView.on() ? {} : scene.hidden, more = [], away = App.nodes.length - MapView.onStage().nodes.length;   // The map draws them all.
    if (satellites) more.push(`${satellites} more node(s) or provider(s)`);
    if (loops) more.push(`${loops} more sub-loop(s)`);
    renderIf("readout", { lines, more, away }, () => {
      const active = document.activeElement, keep = $("readout").contains(active) ? active.dataset.id : null;
      const kids = lines.map(([id, ...cells]) => {
        const button = el("button", null, "pick");
        button.dataset.id = id;
        button.append(row(...cells));
        button.onclick = () => { setFocus(focusId === id ? null : id); $("p-stage").scrollTop = 0; };
        return button;
      });
      if (!kids.length && !away) kids.push(el("p", "No nodes or enabled providers yet. Start a worker, or add a provider under Settings."));
      if (more.length) kids.push(el("p", `Not drawn: ${more.join(", ")}. See Nodes & Tok/s.`, "muted"));
      if (away) kids.push(el("p", `${away} ${away === 1 ? "PC" : "PCs"} not seen lately ${away === 1 ? "is" : "are"} listed under Nodes & Tok/s.`, "muted"));
      $("readout").replaceChildren(...kids);
      if (keep) kids.find((b) => b.dataset.id === keep)?.focus({ preventScroll: true });
    });
  }

  function renderStage() {
    // A fixed-size scene for the text views, so they work while the canvas is hidden.
    App.scene = map(390, 540);
    if (MapView.on()) MapView.update();
    readout(App.scene);
    if (!MapView.on()) inspect();
    redraw();
  }

  function motionChanged() {  // Follows the system setting live.
    $("motion").disabled = reduced.matches;
    $("motionLabel").textContent = reduced.matches ? "Motion (off in system settings)" : "Motion";
    redraw();
  }

  function initStage() {
    for (const name of TOGGLES) {
      try { $(name).checked = localStorage.getItem("acc." + name) !== "0"; } catch (e) { $(name).checked = true; }
      $(name).onchange = () => {
        try { localStorage.setItem("acc." + name, $(name).checked ? "1" : "0"); } catch (e) {}
        redraw();
      };
    }
    const canvas = $("stage"), under = (e) => (posed ? OrbitalMotion.hit(posed, e.offsetX, e.offsetY) : null);
    canvas.onclick = (e) => setFocus(under(e));  // The hub and empty space both mean "back".
    canvas.onpointermove = (e) => { canvas.style.cursor = under(e) ? "pointer" : ""; };
    $("inspectorBack").onclick = () => setFocus(null);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && focusId && !$("p-stage").hidden) setFocus(null); });
    // Its own query object: reading .matches every frame can swallow the change event on `reduced`.
    changes.addEventListener("change", motionChanged);
    new ResizeObserver(() => draw()).observe(canvas);
    motionChanged();
  }

  Object.assign(root, { renderStage, initStage, scheduleStage: redraw });
})(window);
