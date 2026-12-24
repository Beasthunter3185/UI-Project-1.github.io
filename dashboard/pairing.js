// Nodes tab: PCs that ask to join, their roles, their load, and shutting one out.
(function (root) {
  const NODE_ROLES = ["developer", "tester", "contrarian", "planner"];
  const gb = (mb) => `${(mb / 1024).toFixed(mb < 10240 ? 1 : 0)} GB`;

  // What the asking PC says about itself. It has not been checked, so it is only a description.
  function hardwareText(h) {
    const gpus = Array.isArray(h.gpus) ? h.gpus : [];
    const parts = gpus.filter((g) => g && g.name).map((g) => `${g.name}${g.vram_mb ? `, ${gb(g.vram_mb)}` : ""}`);
    if (h.ram_gb) parts.push(`${h.ram_gb} GB memory`);
    return parts.join("; ") || "no hardware reported";
  }

  // One line about a PC's free capacity. Only what was measured is named.
  function loadText(l) {
    if (!l) return "";
    const parts = [];
    if (l.waiting) parts.push(`takes no new work: ${l.waiting}`);
    if (l.gpu_total_mb != null && l.gpu_other_mb != null) parts.push(`${gb(Math.max(0, l.gpu_total_mb - l.gpu_other_mb))} of ${gb(l.gpu_total_mb)} graphics memory for models`);
    if (l.cpu_percent != null) parts.push(`processor ${Math.round(l.cpu_percent)}%`);
    if (l.ram_free_mb != null) parts.push(`${gb(l.ram_free_mb)} memory free`);
    if (l.disk_free_gb != null) parts.push(`${Math.round(l.disk_free_gb)} GB disk free`);
    if (l.on_battery) parts.push("on battery");
    return parts.join(", ");
  }
  const accessText = (a) => a === "own" ? "own access" : a === "withdrawn" ? "shut out" : "shared token";
  const pure = { hardwareText, loadText, accessText };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  async function act(button, work) {
    button.disabled = true;
    try { await work(); } catch (err) { alert(err.message); }
    button.disabled = false;
    await refreshAll();
  }

  function rolePicker(chosen) {
    const box = el("div", null, "row");
    for (const role of new Set([...NODE_ROLES, ...chosen])) {
      const label = el("label", null, "check"), tick = el("input");
      tick.type = "checkbox"; tick.value = role; tick.checked = chosen.includes(role);
      label.append(tick, ` ${role}`); box.append(label);
    }
    box.roles = () => [...box.querySelectorAll("input:checked")].map((i) => i.value);
    return box;
  }

  function card(p) {
    const box = el("div", null, "card"), id = encodeURIComponent(p.request_id), roles = rolePicker(NODE_ROLES);
    const code = el("p", p.code, "paircode"), buttons = el("div", null, "row");
    const yes = el("button", "Codes match, let it join"), no = el("button", "Reject");
    yes.onclick = () => act(yes, () => post(`/enroll/${id}/approve`, { roles: roles.roles() }));
    no.onclick = () => act(no, () => api(`/enroll/${id}/reject`, { method: "POST" }));
    buttons.append(yes, no);
    box.append(el("b", `${p.node_id} asks to join`), el("small", `${hardwareText(p.hardware)}. From ${p.address || "an unknown address"}.`), code,
      el("p", "Let it join only if that PC's screen shows the same code.", "muted"));
    if (p.replaces) box.append(el("p", `A PC named ${p.node_id} exists. This one takes its place and the old one is shut out.`, "err"));
    box.append(el("p", "Work it may do:", "muted"), roles, buttons);
    return box;
  }

  async function loadPairing() {
    const waiting = await api("/enroll").catch(() => []);  // An older coordinator has none.
    renderIf("pairing", waiting, () => $("pairing").replaceChildren(...waiting.map(card)));
  }

  // Under each PC: change its roles, or shut it out.
  function access(n) {
    const box = el("details"), roles = rolePicker(n.roleList), buttons = el("div", null, "row"), path = `/nodes/${encodeURIComponent(n.id)}`;
    const save = el("button", "Save roles"), out = el("button", "Shut out this PC");
    save.onclick = () => act(save, () => post(`${path}/roles`, { roles: roles.roles() }, "PATCH"));
    out.onclick = () => {
      if (confirm(`Shut out ${n.id}? Its work goes back in the queue. To return, it must ask to join again.`)) act(out, () => api(`${path}/withdraw`, { method: "POST" }));
    };
    buttons.append(save); if (n.access !== "withdrawn") buttons.append(out);
    if (!n.online || n.access === "withdrawn") {
      const gone = el("button", "Remove");
      gone.onclick = () => {
        if (confirm(`Remove ${n.id} from the list? It is also shut out. Its history is kept, and it can ask to join again.`)) act(gone, () => api(`${path}/remove`, { method: "POST" }));
      };
      buttons.append(gone);
    }
    box.append(el("summary", "Roles and access"), roles, buttons);
    return box;
  }

  root.Pairing = { ...pure, access };
  root.loadPairing = loadPairing;
})(typeof window !== "undefined" ? window : globalThis);
