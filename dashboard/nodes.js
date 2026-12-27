// Nodes & Tok/s tab: rates, compute switches, waiting work, request limits and shared pools.
const clock = (seconds) => new Date(seconds * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });

// What becomes of a task that no PC can take. now: the coordinator's clock.
// What a cloud provider was asked for in the last 24 hours. Older coordinators do not count it.
function dayText(l) {
  if (l.day_requests === undefined) return "";
  const n = (x) => Number(x).toLocaleString("en"), of = (used, cap, what) => `${n(used)}${cap ? " of " + n(cap) : ""} ${what}`;
  return ` - 24 h: ${of(l.day_requests, l.daily_requests, "requests")}, ${of(l.day_tokens, l.daily_tokens, "tokens")}`;
}

function waitingText(w, now) {
  const since = `${w.role || "task"}, since ${clock(w.since)}. `;
  if (w.moves_at == null) return since + "Waits until a PC is on.";
  return since + (w.moves_at > now ? `Moves to a cloud model in ${Math.ceil((w.moves_at - now) / 60)} min.` : "Moving to a cloud model.");
}

if (typeof module !== "undefined" && module.exports) module.exports = { waitingText };

// Lets the PC turn compute on again by itself after a restart (coordinator/overnight.py).
function overnight(n) {
  const box = el("div", null, "row"), send = async (hours) => {
    try { await post(`/nodes/${encodeURIComponent(n.id)}/overnight`, { hours }); } catch (err) { alert(err.message); }
    await refreshAll();
  };
  const button = (text, action) => { const b = el("button", text); b.onclick = action; box.append(b); };
  if (n.until) {
    box.append(el("span", `If it restarts, compute comes back on by itself until ${clock(n.until)}.`, "muted"));
    button("End this", () => send(0));
  } else if (n.on) {
    const pick = el("select");
    pick.setAttribute("aria-label", `Hours ${n.id} may restart work by itself`);
    pick.append(...[4, 8, 12, 24].map((h) => new Option(`next ${h} hours`, h)));
    pick.value = "12";
    box.append(el("span", "After a restart, turn compute back on for the", "muted"), pick);
    button("Allow", () => send(Number(pick.value)));
  }
  return box;
}

async function setCompute(nodeId, enabled) {
  try { await post(`/nodes/${encodeURIComponent(nodeId)}/compute`, { enabled }); }
  catch (err) { alert(err.message); }
  await refreshAll();
}

const loads = [];  // One line per listed worker, in the order shown.
function foldedNodes(count, open) {
  if (!count) return [];
  const button = el("button", open ? "Hide PCs not seen lately" : `${count} ${count === 1 ? "PC" : "PCs"} not seen lately`);
  button.onclick = () => { Lists.set("nodes", open ? 0 : 1); renderNodes(); };
  return [button];
}
function renderNodes() {
  const clockNow = Stage.coordinatorNow(App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000);
  const { shown, away } = Lists.splitNodes(App, 24 * (App.display.node_days || Lists.DEFAULTS.node_days), clockNow), all = Lists.wanted("nodes") > 0;
  const listed = all ? [...shown, ...away] : shown;
  const nodes = listed.map((n) => ({
    id: n.node_id, on: !!n.compute_enabled, online: !!n.online,
    note: [n.online ? "online" : "offline", n.compute_enabled ? "compute on" : "compute off", Pairing.accessText(n.access),
           n.active_model || n.backend || "no model reported"].join(", "),
    until: n.resume_until && n.resume_until * 1000 > Date.now() ? n.resume_until : null,
    roles: (n.approved_roles || []).join(", ") || "none", roleList: n.approved_roles || [], access: n.access || "shared",
    rate: Stage.rateText(n.tokens_per_sec), usage: Stage.usageText(n.last_usage) }));
  renderIf("nodes", [nodes, away.length, all], () => $("nodeList").replaceChildren(...(nodes.length ? nodes.map((n, i) => {
    const line = row(n.id, n.note, n.rate, n.usage);
    line.firstChild.append(el("small", `approved roles: ${n.roles}`));
    const button = el("button", n.on ? "Turn compute off" : "Turn compute on");
    button.onclick = () => setCompute(n.id, !n.on);
    line.firstChild.append(loads[i] = el("small"), ...(n.access === "withdrawn" ? [] : [button, overnight(n)]), Pairing.access(n));
    return line;
  }) : away.length ? [] : [el("p", "No worker has registered yet.", "muted")]), ...foldedNodes(away.length, all)));

  // Changes with every heartbeat, so it is written apart: a redraw would close an open form.
  listed.forEach((n, i) => { if (loads[i]) loads[i].textContent = Pairing.loadText(n.load); });

  const limits = new Map(((App.limits || {}).providers || []).map((p) => [p.provider_id, p]));
  const now = Stage.coordinatorNow(App.limits, (performance.now() - App.limitsAt) / 1000, Date.now() / 1000);
  const held = (App.waiting || []).map((w) => [w.topic, waitingText(w, now)]);
  renderIf("waiting", held, () => {
    $("waitingBox").hidden = !held.length;
    $("waitingList").replaceChildren(...held.map(([topic, note]) => row(topic, note, "", "")));
  });
  const rows = providers.map((p) => {
    const l = limits.get(p.provider_id) || {}, left = l.cooldown_until ? Math.ceil(l.cooldown_until - now) : 0;
    const use = l.rpm ? `${l.requests_in_window} of ${l.rpm} requests this minute` : "limit unknown";
    const spent = l.day_opens_at ? `used up, next in ${Math.max(1, Math.ceil((l.day_opens_at - now) / 3600))} h` : "";
    return [p.label, `${p.kind}${p.free_only ? ", free models only" : ""}, ${p.enabled ? left > 0 ? `429, ${left} s left` : spent || use : "disabled"}${dayText(l)}`,
            Stage.rateText(p.tokens_per_sec), Stage.usageText(p.last_usage)];
  });
  renderIf("cloud", rows, () => $("cloudList").replaceChildren(...(rows.length ? rows.map((r) => row(...r)) : [el("p", "No cloud providers.", "muted")])));

  const pools = Object.entries((App.limits || {}).pools || {});
  renderIf("pools", pools, () => $("poolList").replaceChildren(...pools.map(([role, p]) => row(role, "slots shared by all runs", `${p.in_use} of ${p.cap}`, "in use"))));
}
