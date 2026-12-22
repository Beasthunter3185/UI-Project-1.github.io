// Nodes & Tok/s tab: rates, compute switches, request limits and shared pools.
async function setCompute(nodeId, enabled) {
  try { await post(`/nodes/${encodeURIComponent(nodeId)}/compute`, { enabled }); }
  catch (err) { alert(err.message); }
  await refreshAll();
}

function renderNodes() {
  const nodes = App.nodes.map((n) => ({
    id: n.node_id, on: !!n.compute_enabled,
    note: [n.online ? "online" : "offline", n.compute_enabled ? "compute on" : "compute off",
           n.active_model || n.backend || "no model reported"].join(", "),
    roles: (n.approved_roles || []).join(", ") || "none",
    rate: Stage.rateText(n.tokens_per_sec), usage: Stage.usageText(n.last_usage) }));
  renderIf("nodes", nodes, () => $("nodeList").replaceChildren(...(nodes.length ? nodes.map((n) => {
    const line = row(n.id, n.note, n.rate, n.usage);
    line.firstChild.append(el("small", `approved roles: ${n.roles}`));
    const button = el("button", n.on ? "Turn compute off" : "Turn compute on");
    button.onclick = () => setCompute(n.id, !n.on);
    line.firstChild.append(button);
    return line;
  }) : [el("p", "No worker has registered yet.", "muted")])));

  const limits = new Map(((App.limits || {}).providers || []).map((p) => [p.provider_id, p]));
  const now = Stage.coordinatorNow(App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000);
  const rows = providers.map((p) => {
    const l = limits.get(p.provider_id) || {}, left = l.cooldown_until ? Math.ceil(l.cooldown_until - now) : 0;
    const use = l.rpm ? `${l.requests_in_window} of ${l.rpm} requests this minute` : "limit unknown";
    return [p.label, `${p.kind}${p.free_only ? ", free models only" : ""}, ${p.enabled ? left > 0 ? `429, ${left} s left` : use : "disabled"}`,
            Stage.rateText(p.tokens_per_sec), Stage.usageText(p.last_usage)];
  });
  renderIf("cloud", rows, () => $("cloudList").replaceChildren(...(rows.length ? rows.map((r) => row(...r)) : [el("p", "No cloud providers.", "muted")])));

  const pools = Object.entries((App.limits || {}).pools || {});
  renderIf("pools", pools, () => $("poolList").replaceChildren(...pools.map(([role, p]) => row(role, "slots shared by all runs", `${p.in_use} of ${p.cap}`, "in use"))));
}
