// Tabs, the sticky run bar and polling. The first part is pure (tested under node).
(function (root) {
  // What the bar offers. A blocked run offers Unblock and Remove in New run's place;
  // on a phone Stop then shows only while there is PC work to stop.
  function barModel(run, hubState, nodes) {
    const on = nodes.filter((n) => n.compute_enabled).map((n) => n.node_id);
    return {
      topic: run ? run.topic : "No runs yet",
      state: !run ? "IDLE" : hubState === "RUNNING" ? `RUNNING, ${run.stage}` : hubState,
      hub: run ? hubState : "IDLE",
      unblock: !!run && run.stage === "BLOCKED", stop: on };
  }
  // The body is required even when empty: a bodyless unblock is a 422.
  const unblockRequest = (runId) => ({ path: `/runs/${encodeURIComponent(runId)}/unblock`, body: {} });

  const pure = { barModel, unblockRequest };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  function renderBar() {
    const m = barModel(App.run, App.scene.hub.state, App.nodes);
    renderIf("bar", { m, stale: App.staleSince }, () => {
      $("barTopic").textContent = m.topic; $("barTopic").title = m.topic;
      $("barState").textContent = App.staleSince ? `Not connected since ${App.staleSince}. Showing old data.` : m.state;
      $("barState").className = App.staleSince ? "err" : "state " + m.hub;
      $("unblock").hidden = $("removeRun").hidden = !m.unblock;
      $("bar").classList.toggle("blocked", m.unblock);
      $("bar").classList.toggle("idle", !m.stop.length);
      $("stop").disabled = !m.stop.length;
      $("stop").textContent = m.stop.length || !App.nodes.length ? "Stop PC work" : "PC work is off";
    });
  }

  async function unblock() {
    const r = unblockRequest(App.runId);
    $("unblock").disabled = true;
    try { await post(r.path, r.body); } catch (err) { alert(err.message); }
    await refreshAll();
    $("unblock").disabled = false;
  }

  async function stopWork() {
    const ids = barModel(App.run, "", App.nodes).stop;
    if (!confirm(`Turn compute off on ${ids.join(", ")}? Work in progress there stops and goes back in the queue. Cloud calls are not stopped.`)) return false;
    $("stop").disabled = true;
    const done = await Promise.allSettled(ids.map((id) => post(`/nodes/${encodeURIComponent(id)}/compute`, { enabled: false })));
    const failed = ids.filter((_, i) => done[i].status === "rejected");
    drawn.bar = null;
    await refreshAll();
    if (failed.length) alert(`Could not stop ${failed.join(", ")}. Compute may still be on there.`);
  }

  const tabs = [...document.querySelectorAll("[role=tab]")];
  const OLD = { plan: "build", deploy: "settings" };  // Names in older links and bookmarks.
  function openTab(asked, focus) {
    const name = OLD[asked] || asked;
    for (const t of tabs) {
      const on = t.id === "t-" + name;
      t.setAttribute("aria-selected", on); t.tabIndex = on ? 0 : -1;
      $(t.getAttribute("aria-controls")).hidden = !on;
      if (on && focus) t.focus();
    }
    history.replaceState(null, "", "#" + name);
    scheduleStage();
    if (App.loaded && (name === "dag" || name === "ask" || name === "build" || name === "settings" || name === "nodes")) refreshAll();  // Through the queue, so two runs never draw at once.
  }

  // Form selects are rebuilt only when the provider list really changed, not on every poll.
  function syncProviders(list) {
    providers = list;
    renderIf("providers", list.map((p) => [p.provider_id, p.label, p.kind, p.enabled, p.default_model, p.free_only]),
      () => { renderProviderSelect(); ModelLists.draw(); });
  }

  async function load() {
    const [nodes, list, limits, items, found] = await Promise.all(
      [...["/nodes", "/providers", "/limits", "/action-items"].map((path) => api(path)), loadRunList()]);
    const runs = found.runs;
    const waiting = await api("/nodes/waiting").catch(() => []);  // An older coordinator has none.
    const picked = () => (App.pinned ? App.runId : null), wanted = picked();
    const limitsAt = performance.now(), id = Stage.chooseRun(runs, wanted);
    const [run, held] = id ? await Promise.all([api(`/runs/${encodeURIComponent(id)}`),
      api(`/runs/${encodeURIComponent(id)}/loop-schema`).catch(() => null)]) : [null, null];
    // A PC can be busy on a run that is not on show, so the map also reads the other running ones.
    const busy = MapView.on() ? runs.filter((r) => r.status === "running" && r.run_id !== id).slice(0, 3) : [];
    App.others = (await Promise.all(busy.map((r) => api(`/runs/${encodeURIComponent(r.run_id)}`).catch(() => null))))
      .flatMap((r) => (r ? r.tasks : []));
    if (picked() !== wanted) return load();  // Another run was opened meanwhile: never put the old one back.
    Object.assign(App, { nodes, waiting, limits, limitsAt, items, runs, run, runId: id,
      olderRuns: found.older, removedRuns: found.removed, display: found.display, blocked: found.blocked || runs.filter((r) => r.stage === "BLOCKED"),
      schema: held && held.schema, loaded: true, staleSince: null });
    syncProviders(list);
    noteNodeModels(nodes);
  }

  async function refreshOnce() {
    try { await load(); } catch (err) {
      App.staleSince = App.staleSince || new Date().toLocaleTimeString();
      if (!App.loaded) { $("barTopic").textContent = "Cannot reach the coordinator"; $("barState").textContent = err.message.slice(0, 120); $("barState").className = "err"; return; }
    }
    renderStage(); renderBar(); renderNodes();
    if (App.staleSince) return;
    renderBlocked();
    Permits.look();
    if (!$("p-ask").hidden) loadAsk();
    if (!$("p-build").hidden) loadPlan();
    if (!$("p-settings").hidden) { Settings.load().catch(() => {}); loadGithub(); loadTools(); }
    if (!$("p-nodes").hidden) loadPairing();
    await Promise.all([renderRuns(), loadNeeds(App.items), loadNotes()]).catch(() => {});
  }

  // One refresh at a time. Polls skip a busy turn; an action always gets a fresh load after it.
  let chain = Promise.resolve(), waiting = 0;
  function refreshAll(poll) {
    if (poll === true && waiting) return chain;
    waiting += 1;
    chain = chain.then(refreshOnce).catch((err) => console.error(err)).finally(() => { waiting -= 1; });
    return chain;
  }

  const initMap = () => MapView.initMap();
  Object.assign(root, { openTab, refreshAll, stopWork });

  tabs.forEach((t, i) => {
    t.onclick = () => openTab(t.id.slice(2));
    t.onkeydown = (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (step) { e.preventDefault(); openTab(tabs[(i + step + tabs.length) % tabs.length].id.slice(2), true); }
    };
  });
  $("unblock").onclick = unblock; $("removeRun").onclick = () => removeRuns([App.run]); $("stop").onclick = stopWork; $("newRun").onclick = async () => { openTab("build"); await PlanChat.open(null); $("topic").focus(); };

  (async () => {
    initMap();
    initStage();
    const wanted = location.hash.slice(1);
    openTab(OLD[wanted] || tabs.some((t) => t.id === "t-" + wanted) ? wanted : "stage");
    renderProviderSelect(); showFreeToggle();
    const cfg = await fetch("/config/poll").then((r) => r.json()).catch(() => ({}));
    await refreshAll();
    loadOllamaTags();
    ModelCheck.load();
    ModelLists.load();   // After the providers, so their names are known.
    setInterval(() => { if (!document.hidden) refreshAll(true); }, cfg.poll_interval_ms || 4000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshAll(true); scheduleStage(); });
  })();
})(typeof window !== "undefined" ? window : globalThis);
