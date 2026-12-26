// Nodes tab: removing a PC that is out of service, the list of removed ones, and restoring them.
(function (root) {
  // What to ask before removing. found: GET /nodes/{id}/removal, or null from an older coordinator.
  function question(id, found) {
    const work = (found && found.unpublished) || [], more = work.length - 5;
    return `Remove ${id}? It is shut out and hidden. Its history is kept, and you can restore it.`
      + (work.length ? `\n\nFinished work in its repo folder that has not been published from here:\n${work.slice(0, 5).map((w) => "- " + w).join("\n")}`
        + (more > 0 ? `\n- and ${more} more` : "") + "\nKeep that folder if you still need it." : "");
  }
  const refusal = (id, found) => (found && found.blocked ? `${id} cannot be removed yet: ${found.blocked}.` : "");
  const pure = { question, refusal };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  const path = (id, end) => `/nodes/${encodeURIComponent(id)}/${end}`;
  async function send(id, verb) {
    try { await api(path(id, verb), { method: "POST" }); } catch (err) { alert(PlanChat.problem(err)); }
    await refreshAll();
    await load();
  }

  async function remove(id) {
    let found = null;
    try { found = await api(path(id, "removal")); } catch (err) { if (!/^404/.test(err.message)) return alert(PlanChat.problem(err)); }
    const no = refusal(id, found);
    if (no) return alert(no);
    if (confirm(question(id, found))) await send(id, "remove");
  }

  const box = el("details"), list = el("div");
  box.append(el("summary", "Removed PCs"),
    el("p", "Removed PCs are shut out and hidden. A restored PC is listed again, and works again once it has asked to join and you let it.", "muted"), list);
  box.ontoggle = () => load();
  $("nodeList").after(box);

  async function load() {
    if (!box.open) return;
    try {
      const gone = await api("/nodes/removed");
      list.replaceChildren(...(gone.length ? gone.map((n) => {
        const line = row(n.node_id, `removed ${new Date(n.removed_at * 1000).toLocaleString()}`, "", ""), back = el("button", "Restore");
        back.setAttribute("aria-label", `Restore ${n.node_id}`);
        back.onclick = () => { back.disabled = true; send(n.node_id, "restore"); };
        line.lastChild.replaceChildren(back);
        return line;
      }) : [el("p", "No removed PCs.", "muted")]));
    } catch (err) { list.replaceChildren(el("p", /^40[45]/.test(err.message) ? "This needs the updated coordinator." : PlanChat.problem(err), "err")); }
  }

  root.RemovedPcs = { ...pure, remove };
})(typeof window !== "undefined" ? window : globalThis);
