// Build tab, plans: a plan as a read-only card, and the list of its versions. Bringing one back saves it as
// a new version, so nothing is ever overwritten.
(function (root) {
  const line = (v) => [`Version ${v.version}`, `${v.author === "planner" ? "written by a model" : "saved by you"}, ${new Date(v.created_at * 1000).toLocaleString()}`,
    `${v.parts} ${v.parts === 1 ? "part" : "parts"}`];
  const pure = { line };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  function render(card, draft, repo, marks, warnings = []) {
    const shown = PlanCard.model({ schema: { sub_loops: draft.parts.map((p) => ({ ...p, sub_loop_id: p.id, brief: p })) },
      repo: repo ? { name: "", base_ref: "", checks: [] } : null });
    for (const p of shown.parts) {
      const part = draft.parts.find((x) => x.id === p.id);
      p.lines.push(...PlanSources.markLines((marks || {})[p.id]));
      if ((part.checks || []).length) p.lines.push("Checks: " + part.checks.join(", "));
      if (part.source) p.lines.unshift("Repo " + part.source);
    }
    PlanCard.render(document, card, { about: [draft.summary, ...(draft.open_questions || []).map((q) => "Open question: " + q)].filter(Boolean), parts: shown.parts, warnings });
  }

  const box = el("details"), list = el("div");
  let session = null, loaded = "";
  box.append(el("summary", "Versions"), list);
  $("planDraft").after(box);
  box.ontoggle = () => load();

  async function look(v, place, button) {
    if (place.firstChild) { place.replaceChildren(); button.textContent = "Look at it"; return; }
    try {
      const card = el("div", null, "card"), found = await api(`/schematics/${encodeURIComponent(session.session_id)}/drafts/${v.version}`);
      render(card, found.draft, session.sources.length > 0, null);
      place.replaceChildren(card); button.textContent = "Close";
    } catch (err) { place.replaceChildren(el("p", PlanChat.problem(err), "err")); }
  }

  function bringBack(v) {
    if (!PlanDraft.clean() && !confirm("Discard your unsaved changes?")) return;
    PlanChat.act(async (path) => {
      const old = await api(`${path}/drafts/${v.version}`);
      await post(path + "/draft", { base_version: session.latest_version, draft: old.draft }, "PUT");
      PlanDraft.forget();
    });
  }

  async function load() {
    const wanted = session && JSON.stringify([session.session_id, session.latest_version, session.status]);
    if (!box.open || !session || loaded === wanted) return;
    loaded = wanted;
    try {
      const found = await api(`/schematics/${encodeURIComponent(session.session_id)}/drafts`);
      if (loaded !== wanted) return;
      list.replaceChildren(...found.map((v) => {
        const [title, note, parts] = line(v), one = row(title, note, parts, v.version === session.latest_version ? "newest" : ""), place = el("div"), tools = el("div", null, "row");
        const see = PlanParts.button("Look at it", () => look(v, place, see));
        see.setAttribute("aria-label", `Look at version ${v.version}`);
        tools.append(see);
        if (v.version !== session.latest_version && session.status === "open") {
          const back = PlanParts.button("Bring it back", () => bringBack(v));
          back.setAttribute("aria-label", `Bring back version ${v.version}`);
          tools.append(back);
        }
        if (v.summary) one.firstChild.append(el("small", v.summary));
        const all = el("div"); all.append(one, tools, place);
        return all;
      }));
    } catch (err) { loaded = ""; list.replaceChildren(el("p", /^404/.test(err.message) ? "This needs the updated coordinator." : PlanChat.problem(err), "err")); }
  }

  function show(next) {
    if (!session || session.session_id !== next.session_id) { box.open = false; loaded = ""; list.replaceChildren(); }
    session = next; box.hidden = !next.latest_version;
    load();
  }
  root.PlanVersions = { ...pure, show, render };
})(typeof window !== "undefined" ? window : globalThis);
