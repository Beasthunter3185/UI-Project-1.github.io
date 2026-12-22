// Live Stage: API replies -> mapper input -> canvas. The first half is pure (tested under node).
(function (root) {
  // The run to show: the pinned one, else the newest unfinished one, else the newest.
  // `runs` comes newest first from GET /runs.
  function chooseRun(runs, pinnedId) {
    if (pinnedId) return pinnedId;
    const found = runs.find((r) => r.status !== "completed") || runs[0];
    return found ? found.run_id : null;
  }

  // Only the server's measured rate, or null. A missing field (older coordinator) is null too.
  const rate = (row) => (typeof row.tokens_per_sec === "number" ? row.tokens_per_sec : null);

  function stageInput(state, providers, now) {
    const tps = {};
    for (const n of state.nodes) tps[n.node_id] = rate(n);
    for (const p of providers) tps[p.provider_id] = rate(p);
    return { now, run: state.run, nodes: state.nodes, providers, limits: state.limits,
             actionItems: state.items, schema: state.schema, tps };
  }

  const rateText = (tps) => (tps == null ? "tok/s n/a" : `${tps.toFixed(tps < 10 ? 1 : 0)} tok/s`);

  // Says what the time covers: Ollama reports generation time, cloud calls are timed whole.
  function usageText(u) {
    if (!u) return "no calls measured";
    const tokens = `last call ${u.output_tokens == null ? "unknown" : u.output_tokens} tokens`;
    if (u.duration_seconds == null) return `${tokens}, time not reported`;
    const kind = u.duration_source === "backend" ? "generation time"
      : u.duration_source === "wall" ? "whole request, including network" : "timing kind unknown";
    return `${tokens} in ${u.duration_seconds.toFixed(1)} s (${kind})`;
  }

  // Cooldown ends are on the coordinator's clock; `now` in GET /limits lines ours up with it.
  const coordinatorNow = (limits, sinceFetch, browserNow) =>
    (limits && typeof limits.now === "number" ? limits.now + sinceFetch : browserNow);

  const pure = { chooseRun, stageInput, rateText, usageText, coordinatorNow };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  const FRAME_MS = 30;  // About 30 frames a second is plenty for motion this slow.
  const DUST_KEY = "acc.dust";
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  let clock = { flow: 0, theta: {} }, last = null, raf = 0;

  const liveInput = () => stageInput(App, providers, coordinatorNow(
    App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000));

  function draw() {
    const canvas = $("stage"), box = canvas.getBoundingClientRect();
    if (!box.width || !App.loaded) return null;
    const dpr = Math.min(devicePixelRatio || 1, 3), w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const ctx = canvas.getContext("2d");
    const scene = Orbital.mapState(liveInput(), { width: box.width, height: box.height, clock, reducedMotion: still.matches });
    const dots = $("dust").checked ? OrbitalDust.dust(scene, { time: clock.flow / Orbital.P.flowPx }) : [];
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, box.width, box.height);
    OrbitalRender.drawCanvas(ctx, OrbitalRender.primitives(scene, dots));
    return scene;
  }

  function frame(t) {
    raf = 0;
    if (last == null || t - last >= FRAME_MS) {
      const scene = draw();
      if (scene && last != null) clock = Orbital.advance(clock, scene, (t - last) / 1000);
      last = t;
    }
    schedule();
  }

  // No frames for reduced motion, a hidden page or tab, stale data, or a scene with nothing moving.
  function schedule() {
    const moving = $("dust").checked || (App.scene && App.scene.links.some((l) => l.state === "active"));
    const run = moving && App.loaded && !still.matches && !App.staleSince && !document.hidden && !$("p-stage").hidden;
    if (run && !raf) raf = requestAnimationFrame(frame);
    if (!run) { cancelAnimationFrame(raf); raf = 0; last = null; }
  }

  function readout(scene) {
    const lines = scene.satellites.map((s) => [s.label, s.tier, s.text, s.all.map((l) => l.id).join(", ") || "no sub-loops"]);
    const { satellites, loops } = scene.hidden, more = [];
    if (satellites) more.push(`${satellites} more node(s) or provider(s)`);
    if (loops) more.push(`${loops} more sub-loop(s)`);
    renderIf("readout", { lines, more }, () => {
      const kids = lines.map((l) => row(...l));
      if (!kids.length) kids.push(el("p", "No nodes or enabled providers yet. Start a worker, or add a provider under Deploy."));
      if (more.length) kids.push(el("p", `Not drawn: ${more.join(", ")}. See Nodes & Tok/s.`, "muted"));
      $("readout").replaceChildren(...kids);
    });
  }

  function renderStage() {
    // A fixed-size scene for the text views, so they work while the canvas is hidden.
    App.scene = Orbital.mapState(liveInput(), { width: 390, height: 540, reducedMotion: true });
    readout(App.scene); draw(); schedule();
  }

  function initStage() {
    try { $("dust").checked = localStorage.getItem(DUST_KEY) !== "0"; } catch (e) {}
    $("dust").onchange = () => {
      try { localStorage.setItem(DUST_KEY, $("dust").checked ? "1" : "0"); } catch (e) {}
      draw(); schedule();
    };
    still.addEventListener("change", () => { draw(); schedule(); });
    new ResizeObserver(draw).observe($("stage"));
  }

  Object.assign(root, { Stage: pure, renderStage, initStage, scheduleStage: () => { draw(); schedule(); } });
})(typeof window !== "undefined" ? window : globalThis);
