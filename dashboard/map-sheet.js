// The panel that opens when an orb on the map is tapped: its facts, and what needs you there.
(function (root) {
  let openId = null, seen = null;

  function facts(id, model) {
    if (id === "hub") {
      const run = App.run;
      return [["Run", run ? run.topic : "none yet"], ["State", run ? `${run.stage}, ${run.status}` : "idle"]];
    }
    const row = model.nodes.find((n) => n.id === id);
    const rows = [["Status", row.status], ["Model", row.source.active_model || row.source.default_model || "not reported"],
      ["Rate", Stage.rateText(row.tps)], ["Last call", Stage.usageText(row.source.last_usage).replace(/^last call /, "")]];
    if (row.live) rows.push(["Live", `${row.live.pieces} pieces written, about ${row.live.pieces_per_sec} a second`]);
    rows.push(["Working on", row.tasks.map((t) => t.loop || t.role).join(", ") || "nothing in this run"]);
    return rows;
  }

  // The same cards as the Alerts tab, so a plan is shown in full before it can be approved.
  async function refresh(model) {
    if (!openId || !model) return;
    if (openId !== "hub" && !model.nodes.some((n) => n.id === openId)) return close();
    const id = openId, row = model.nodes.find((n) => n.id === id);
    $("mapName").textContent = id === "hub" ? "Agent Coordinator" : row.label;
    renderIf("mapFacts", [id, facts(id, model)], () => $("mapFacts").replaceChildren(
      ...facts(id, model).flatMap(([name, value]) => [el("dt", name), el("dd", value)])));
    const models = await Approvals.needModels(model.items[id] || []);
    if (openId !== id) return;
    const signature = JSON.stringify([id, models]);
    if (signature === seen) return;            // Never replace a button under a finger for nothing.
    seen = signature;
    Approvals.renderNeeds(document, $("mapNeeds"), models, Approvals.handlers());
  }

  function open(id, model) {
    openId = id; seen = null; delete drawn.mapFacts;
    $("mapSheet").hidden = false;
    refresh(model).catch((err) => console.error(err));
  }
  function close() { openId = null; $("mapSheet").hidden = true; }

  $("mapClose").onclick = close;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && openId) close(); });
  root.MapSheet = { open, close, refresh: (model) => refresh(model).catch((err) => console.error(err)) };
})(window);
