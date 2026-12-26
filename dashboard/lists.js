// Short lists: "Show N more" buttons, and which PCs are worth showing. Limits are for display only.
(function (root) {
  const STEP = 20, DEFAULTS = { node_days: 7, stage_hours: 24 };
  const asked = {};  // How many more lines the reader asked for, per list. Kept across refreshes.

  // Splits PCs into those seen since `hours` ago or holding work, and the others.
  // state: the App object. now: the coordinator's clock.
  function splitNodes(state, hours, now) {
    const tied = new Set((state.runs || []).filter((r) => r.status !== "completed").map((r) => r.repo_node_id));
    for (const t of [...((state.run && state.run.tasks) || []), ...(state.others || [])]) if (t.status === "leased") tied.add(t.claimed_by);
    const shown = [], away = [];
    for (const n of state.nodes) {
      // seen_at also counts pairing, so a new PC that never connected is not hidden.
      const recent = n.online || !n.seen_at || n.seen_at > now - hours * 3600;
      (recent || tied.has(n.node_id) ? shown : away).push(n);
    }
    return { shown, away };
  }

  const wanted = (key) => asked[key] || 0;
  // [text, new number] for each button under a list that leaves out `older` lines.
  function choices(key, older) {
    const next = Math.min(STEP, older), out = [];
    if (older > 0) out.push([next < older ? `Show ${next} more of ${older}` : `Show ${older} more`, wanted(key) + next]);
    if (wanted(key)) out.push(["Show fewer", 0]);
    return out;
  }

  const pure = { splitNodes, choices, wanted, set: (key, n) => { asked[key] = n; }, STEP, DEFAULTS };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  function buttons(key, older, reload = refreshAll) {
    const found = choices(key, older).map(([text, n]) => {
      const button = el("button", text);
      button.onclick = () => { button.disabled = true; asked[key] = n; reload(); };
      return button;
    });
    if (!found.length) return [];
    const box = el("div", null, "row");
    box.append(...found);
    return [box];
  }
  root.Lists = { ...pure, buttons };
})(typeof window !== "undefined" ? window : globalThis);
