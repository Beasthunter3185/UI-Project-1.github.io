// Build tab, plans: the repos of the open plan, their file names, and what a part shows about them.
// Loaded before plan-draft.js.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  // Who may read the chat. The coordinator enforces it (schematic_planner._check_privacy).
  // Each source: { name, allow_cloud_review, allow_cloud }.
  function privacy(sources) {
    if (!sources.length) return "No repo: any model in your planning list may read this chat, cloud ones included.";
    const kept = sources.filter((s) => !s.allow_cloud_review && !s.allow_cloud).map((s) => s.name);
    return kept.length ? `This chat stays on your PC because of ${kept.join(", ")}. Cloud models in your planning list are skipped.`
      : "Cloud models in your planning list may read this chat.";
  }

  // [text, is it a problem] about a source's file names.
  function listingText(source, now) {
    const l = source.listing, from = source.base_ref || source.default_branch;
    if (!l) return [`Starts from ${from}. File names not read yet, so wrong paths will not show.`, false];
    if (l.status === "pending") return ["No PC has read the file names yet. You can go on; a wrong path will not be noticed until then. The PC that offers this repo must be on, idle, up to date and started with WORKER_ALLOW_CHECKS=1.", false];
    if (l.status === "failed") return ["Could not read file names: " + l.reason, true];
    const hours = Math.floor((now / 1000 - l.finished_at) / 3600);
    const age = hours < 1 ? "just now" : hours < 48 ? hours + " h ago" : Math.floor(hours / 24) + " days ago";
    return [`Starts from the newest commit of ${from}, read again when you check the plan. Last read ${age}: ${l.sha.slice(0, 10)}, ${l.total} files.`
      + (l.complete ? "" : " Only some of the names were kept."), false];
  }

  // Listed files by what is known about them, as lines for a part.
  function markLines(marks) {
    const of = (kind) => Object.keys(marks || {}).filter((f) => marks[f] === kind), out = [];
    if (of("new").length) out.push("New files, not in the repo now: " + of("new").join(", "));
    if (of("unknown").length) out.push("Not checked against the repo: " + of("unknown").join(", "));
    return out;
  }

  const speed = (tps) => (tps == null ? "" : `, ${tps.toFixed(1)} tok/s last time`);
  const pure = { privacy, listingText, markLines, speed };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const modelName = (c) => `${c.provider_id === "ollama" ? "your PC" : (providerById(c.provider_id) || {}).label || "a removed provider"}, ${c.model || "default model"}`;
  const button = (text, action) => { const b = el("button", text); b.type = "button"; b.onclick = action; return b; };

  function card(s, open) {
    const box = el("div", null, "card"), [text, bad] = listingText(s, Date.now());
    box.append(el("b", s.name), el("div", text, bad ? "err" : "muted"));
    if (!open) return box;
    const line = el("div", null, "row"), base = el("input"), at = (path, end = "") => `${path}/sources/${encodeURIComponent(s.repo_id)}${end}`;
    base.value = s.base_ref || ""; base.placeholder = s.default_branch; base.className = "short";
    base.setAttribute("aria-label", `Branch or commit ${s.name} starts from`);
    const read = button(!s.listing ? "Read file names" : s.listing.status === "failed" ? "Try again" : "Read file names again", () => PlanChat.act(async (path) => {
      const wanted = base.value.trim() || null;
      if (wanted !== (s.base_ref || null)) await post(at(path), { base_ref: wanted }, "PATCH");
      await post(at(path, "/listing"), {});
    }));
    line.append(el("span", "Start from", "muted"), base, read);
    box.append(line);
    return box;
  }

  function adder(session, repos) {
    const left = repos.filter((r) => !session.sources.some((s) => s.repo_id === r.repo_id));
    const box = el("details");
    if (!left.length) return null;
    const pick = el("select"), consent = el("label", null, "check"), tick = el("input");
    pick.setAttribute("aria-label", "Repo to add");
    pick.append(...left.map((r) => new Option(r.name, r.repo_id)));
    tick.type = "checkbox";
    consent.append(tick, "Let cloud models read this chat although the repo does not allow cloud reviewers (cannot be changed later)");
    const chosen = () => left.find((r) => r.repo_id === pick.value);
    pick.onchange = () => { consent.hidden = chosen().allow_cloud_review; tick.checked = false; };
    pick.onchange();
    box.append(el("summary", "Add a repo"), el("p", "Each repo becomes its own run with its own approval. A repo cannot be taken out again, but one that no part uses makes no run.", "muted"),
      pick, consent, button("Add this repo", () => PlanChat.act((path) => post(path + "/sources", { repo_id: pick.value, allow_cloud: tick.checked }))));
    return box;
  }

  function show(session, repos) {
    renderIf("planSources", [session.session_id, session.status, session.sources, repos], () => {
      const open = session.status === "open", box = $("planSources");
      box.replaceChildren(...session.sources.map((s) => card(s, open)));
      const add = open && adder(session, repos);
      if (add) box.append(add);
    });
  }

  // For the part editor: which repo, what is known about its files, and its models.
  // use(role, choices) changes the part's own model list; [] goes back to the run's.
  function partFacts(part, session, use) {
    const box = el("div"), models = part.role_models || {};
    for (const line of markLines((session.file_marks || {})[part.id])) box.append(el("small", line));
    for (const role of Object.keys(models)) {
      const line = el("div", `${role} uses ${models[role].map(modelName).join(", then ")} `, "row");
      line.append(button("Use the run's models", () => use(role, [])));
      box.append(line);
    }
    const wrote = session.messages.find((m) => m.draft_version === session.latest_version);
    const hints = ((wrote && wrote.suggestions) || {})[part.id] || {};
    for (const role of Object.keys(hints)) {
      const c = hints[role], mine = (models[role] || [])[0];
      if (!part.roles.includes(role) || (mine && mine.provider_id === c.provider_id && mine.model === c.model)) continue;
      const line = el("div", `Suggested ${role}: ${modelName(c)}${speed(c.tokens_per_sec)} `, "row");
      line.append(button("Use it", () => use(role, [{ provider_id: c.provider_id, model: c.model }])));
      box.append(line);
    }
    return box;
  }

  root.PlanSources = { ...pure, show, partFacts };
})(typeof window !== "undefined" ? window : globalThis);
