// Tools section of the Settings tab: which installed tools the agents may use, per repo. Tools are
// installed on a PC, in its Worker app; nothing here can add one. Everything starts off.
(function (root) {
  // Installed tools, then those a repo still names although no PC reports them now.
  function cards(tools, repos) {
    const known = new Set(tools.map((t) => t.id));
    const lost = [...new Set(repos.flatMap((r) => r.tools || []))].filter((id) => !known.has(id));
    return [...tools.map((t) => ({ id: t.id, name: t.name, sendsOut: t.sends_out,
      about: (t.sends_out ? `Questions go to ${t.where || "an unknown place"}.` : "Runs on the PC itself.") + ` Installed on ${t.nodes.join(", ")}.` })),
    ...lost.map((id) => ({ id, name: id, sendsOut: true, about: "No PC has this tool now." }))]
      .map((t) => ({ ...t, repos: repos.map((r) => ({ id: r.repo_id, name: r.name, on: (r.tools || []).includes(t.id) })) }));
  }
  const next = (repo, id, on) => [...(repo.tools || []).filter((t) => t !== id), ...(on ? [id] : [])];
  // Asked only when a question about a repo you keep on your PCs would leave them.
  function question(tool, repo) {
    return tool.sendsOut && !repo.allow_cloud_review
      ? `${repo.name} is set to stay on your PCs. With ${tool.name}, the agents can send short questions out. They are told to leave code and names out, but a model writes the questions. Switch it on?` : null;
  }
  const pure = { cards, next, question };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  const say = (text, bad) => { $("toolMsg").textContent = text; $("toolMsg").className = bad ? "err" : "muted"; };

  async function flip(box, tool, repo) {
    const on = box.checked, ask = on && question(tool, repo);
    if (ask && !confirm(ask)) { box.checked = false; return; }
    box.disabled = true;
    try {
      const saved = await post(`/repos/${encodeURIComponent(repo.repo_id)}`, { tools: next(repo, tool.id, on) }, "PATCH");
      repo.tools = saved.tools;
      say(on ? `${tool.name} is on for new runs on ${repo.name}.` : `${tool.name} is off for ${repo.name}. A task in progress may still finish with it.`);
    } catch (err) { box.checked = !on; say(err.message, true); }
    box.disabled = false;
  }

  function card(tool, repos) {
    const box = el("div", null, "card");
    box.append(el("b", tool.name), el("div", tool.about, "muted"));
    for (const [i, r] of tool.repos.entries()) {
      const line = el("label", null, "check"), tick = el("input");
      tick.type = "checkbox"; tick.checked = r.on;
      tick.onchange = () => flip(tick, tool, repos[i]);
      line.append(tick, document.createTextNode(` Use for ${r.name}`));
      box.append(line);
    }
    if (!repos.length) box.append(el("div", "Tools are used in work on a repo. Add one under GitHub first.", "muted"));
    return box;
  }

  async function loadTools() {
    if (!$("tools").open) return;
    try {
      const [tools, repos] = await Promise.all([api("/tools"), api("/repos")]);
      renderIf("toolList", [tools, repos.map((r) => [r.repo_id, r.name, r.tools, r.allow_cloud_review])], () => {
        const all = cards(tools, repos);
        $("toolList").replaceChildren(...(all.length ? all.map((t) => card(t, repos))
          : [el("p", "No tool is installed yet. On a worker PC, open the Worker app and add one under Tools.", "muted")]));
      });
    } catch (err) { say(/^404/.test(err.message) ? "Tools need the updated coordinator." : err.message, true); }
  }

  $("tools").ontoggle = loadTools;
  root.loadTools = loadTools;
})(typeof window !== "undefined" ? window : globalThis);
