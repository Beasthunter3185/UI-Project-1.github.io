// Removing runs (top bar, Alerts, DAG & Loops) and restoring them. The coordinator hides and stops
// a removed run; it never erases its history.
(function (root) {
  // What the operator is asked. `runs` are the exact ones that will be sent.
  function removeQuestion(runs) {
    const busy = runs.filter((r) => r.stage !== "BLOCKED" && r.status !== "completed").length;
    const what = runs.length === 1 ? `Remove "${runs[0].topic}"?` : `Remove these ${runs.length} runs?\n` +
      runs.slice(0, 5).map((r) => `- ${r.topic}`).join("\n") + (runs.length > 5 ? `\n- and ${runs.length - 5} more` : "");
    return `${what}\n\n${busy ? "Any work still going on for it stops. " : ""}You can restore ${runs.length === 1 ? "it" : "them"} under DAG & Loops, Removed runs.`;
  }

  const pure = { removeQuestion };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // An older coordinator answers 404 or 405, having no such address.
  const explain = (err) => (/^40[45]: \{"detail":"(Not Found|Method Not Allowed)"/.test(err.message)
    ? "The coordinator needs an update before runs can be removed." : err.message);

  async function send(verb, ids) {
    let done = true;
    try { await post("/runs/" + verb, { run_ids: ids }); } catch (err) { done = false; alert(explain(err)); }
    await refreshAll();
    await loadRemoved();
    return done;
  }

  async function removeRuns(runs) {
    if (!runs.length || !runs[0] || !confirm(removeQuestion(runs))) return false;
    const ids = runs.map((r) => r.run_id);
    if (ids.includes(App.runId)) { App.pinned = false; App.runId = null; }  // Show the next run instead.
    return send("remove", ids);
  }

  async function removeById(id) {
    try { return await removeRuns([App.blocked.find((r) => r.run_id === id) || await api(`/runs/${encodeURIComponent(id)}`)]); }
    catch (err) { alert(err.message); return false; }
  }

  function entry(run, label, action) {
    const line = row(run.topic, `${short(run.run_id)}, ${new Date(run.created_at * 1000).toLocaleString()}`, "", "");
    const button = el("button", label);
    button.setAttribute("aria-label", `${label}: ${run.topic}`);
    button.onclick = action;
    line.lastChild.replaceChildren(button);
    return line;
  }

  function renderBlocked() {
    const runs = App.blocked;
    renderIf("blockedRuns", runs.map((r) => [r.run_id, r.topic]), () => {
      if (!runs.length) { $("blockedRuns").replaceChildren(); return; }
      const all = el("button", `Remove all ${runs.length} blocked runs`), tools = el("div", null, "row");
      all.onclick = () => removeRuns(runs);
      if (runs.length > 1) tools.append(all);
      $("blockedRuns").replaceChildren(el("h2", "Blocked runs"),
        el("p", "Open one to unblock it from the top bar, or remove it.", "muted"), tools,
        ...runs.map((r) => {
          const line = entry(r, "Remove", () => removeRuns([r])), open = el("button", "Open");
          open.setAttribute("aria-label", `Open: ${r.topic}`);
          open.onclick = () => selectRun(r.run_id);
          line.firstChild.append(open);
          return line;
        }));
    });
  }

  async function loadRemoved() {
    if (!$("removed").open) return;
    try {
      const want = Lists.STEP + Lists.wanted("removed"), runs = [];
      for (let page = 200; runs.length < want && page === 200;) {  // The coordinator gives at most 200 at once.
        const found = await api(`/runs?removed=true&limit=${Math.min(200, want - runs.length)}&offset=${runs.length}`);
        page = found.length; runs.push(...found.filter((r) => r.removed_at));
      }
      const older = Math.max(0, (App.removedRuns || 0) - runs.length);
      $("removedList").replaceChildren(...(runs.length ? runs.map((r) => entry(r, "Restore", () => send("restore", [r.run_id])))
        : [el("p", "No removed runs.", "muted")]), ...Lists.buttons("removed", older, loadRemoved));
    } catch (err) { $("removedList").replaceChildren(el("p", err.message, "err")); }
  }

  Object.assign(root, { removeRuns, removeById, renderBlocked, loadRemoved });
})(typeof window !== "undefined" ? window : globalThis);
