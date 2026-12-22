// The focused satellite's details, as plain page text over the canvas. facts() is pure.
(function (root) {
  const node = typeof module !== "undefined" && module.exports;
  const S = node ? require("./stage.js") : root.Stage;

  const held = (sec) => (sec < 60 ? `${Math.floor(sec)} s` : sec < 3600 ? `${Math.floor(sec / 60)} min` : `${(sec / 3600).toFixed(1)} h`);

  // sat comes from the mapper; the rest from the API. now is on the coordinator's clock.
  function facts(sat, state, providers, now) {
    const source = state.nodes.find((n) => n.node_id === sat.id) || providers.find((p) => p.provider_id === sat.id) || {};
    const tasks = ((state.run && state.run.tasks) || []).filter((t) => t.status === "leased" && (t.provider_id || t.claimed_by) === sat.id);
    const status = sat.state === "active" ? "active" : sat.text; // The rate has its own line.
    const rows = [["Tier", sat.tier], ["Status", status], ["Rate", S.rateText(sat.tps)], ["Last call", S.usageText(source.last_usage).replace(/^last call /, "")]];
    if (sat.cool) rows.push(["Cooldown", sat.cool.left ? `${Math.ceil(sat.cool.left)} s left` : "at the request limit"]);
    rows.push(["Working on", tasks.map((t) => {
      const loop = (t.payload && t.payload.sub_loop_id) || t.role || "task";
      return t.claimed_at ? `${loop}, held ${held(Math.max(0, now - t.claimed_at))}` : loop;
    }).join("; ") || "nothing in this run"]);
    return rows;
  }

  if (node) { module.exports = { facts, held }; return; }

  function renderInspector(sat, state, list, now) {
    $("inspector").hidden = !sat;
    if (!sat) return;
    $("inspectorName").textContent = sat.label;
    renderIf("inspector", facts(sat, state, list, now), (rows) => $("inspectorFacts").replaceChildren(
      ...rows.flatMap(([name, value]) => [el("dt", name), el("dd", value)])));
  }
  Object.assign(root, { renderInspector });
})(typeof window !== "undefined" ? window : globalThis);
