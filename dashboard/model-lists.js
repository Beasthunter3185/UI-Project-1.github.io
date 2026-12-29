// Settings, Models: one list of models per role, tried from the top. Used by simple runs and plans
// alike (PATCH /config). A new run copies the lists, so a change never touches a run that exists.
(function (root) {
  const MAX = 5, LOCAL = "ollama";
  const ROLES = { developer: ["Developer", "None: your PC's default model writes."], tester: ["Tester", "None: your PC reviews."],
    contrarian: ["Contrarian", "None: your PC reviews."], planner: ["Planner", "None: models cannot answer in a plan yet. You can still write plans yourself."],
    critic: ["Critic", "None: the planner's models are used."],
    assistant: ["Assistant (Ask tab), does the steps", "None: the planner's models are used."],
    assistant_planner: ["Assistant, thinks ahead", "None: the model above plans by itself. For work of several steps: put a strong cloud model here and your PC above."] };

  // --- pure (tested under node) -------------------------------------------------
  const entry = (c) => (c.model ? { provider_id: c.provider_id, model: c.model } : { provider_id: c.provider_id });
  // An empty list clears the role. turns: null on an older coordinator, which does not know them.
  const request = (lists, turns = null) => ({ role_models: Object.fromEntries(Object.keys(ROLES).filter((r) => lists[r]).map((r) => [r, lists[r].map(entry)])),
    ...(turns ? { take_turns: turns.filter((r) => lists[r].length > 1) } : {}) });
  const move = (list, i) => { [list[i - 1], list[i]] = [list[i], list[i - 1]]; };
  // What a new part has ticked: the saved defaults, else pytest. Without a repo nothing is run.
  // The checks on offer for these repos: their own first (Agent Worker, step 10), then the fixed ones. If a repo's code runs only
  // in a separate Linux box, those that would run it outside are left out.
  const offeredChecks = (repos, allowed) => [...new Set(repos.flatMap((r) => r.project_checks || []))].concat(
    allowed.filter((c) => !(repos.some((r) => r.apart) && ["pytest", "svg-build"].includes(c))));
  function startChecks(repos, defaults, allowed) {
    if (!repos.length) return [];
    const offered = offeredChecks(repos, allowed), own = offered.filter((c) => c.startsWith("project:")).slice(0, 4);
    return own.length ? own : (defaults.length ? defaults : ["pytest"]).filter((c) => offered.includes(c));
  }
  // "" if the lists can be sent, else what is wrong.
  function problem(lists) {
    for (const [role, [name]] of Object.entries(ROLES)) {
      const seen = new Set();
      for (const c of lists[role]) {
        const key = JSON.stringify([c.provider_id, c.model || ""]);
        if (seen.has(key)) return `${name}: the same model is listed twice.`;
        seen.add(key);
        if (c.model && !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(c.model)) return `${name}: "${c.model}" is not a model id.`;
      }
    }
    return "";
  }
  const pure = { request, move, startChecks, offeredChecks, problem };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const lists = Object.fromEntries(Object.keys(ROLES).map((r) => [r, []]));
  let turns = null, stored = {}, storedTurns = [], defaults = [], allowed = [];
  let loading = null, dirty = false;  // Read once: polls must not replace what is being edited.
  const say = (text, bad) => { $("modelsMsg").textContent = text; $("modelsMsg").className = bad ? "err" : "muted"; };
  const changed = () => { dirty = true; say("Not saved yet."); };

  function button(text, label, action, off) {
    const b = el("button", text);
    b.type = "button"; b.setAttribute("aria-label", label); b.disabled = !!off; b.onclick = action;
    return b;
  }

  function rung(role, c, i) {
    const line = el("div", null, "rung"), select = el("select"), input = el("input"), what = `${ROLES[role][0]}, choice ${i + 1}`;
    select.setAttribute("aria-label", what + ": runs on");
    select.add(new Option("your PC (Ollama)", LOCAL));
    for (const p of providers) if (p.enabled) select.add(new Option(`${p.label} - ${p.kind}`, p.provider_id));
    select.value = c.provider_id;
    if (select.selectedIndex < 0) { select.add(new Option("not available", c.provider_id)); select.value = c.provider_id; }
    input.value = c.model || ""; input.placeholder = "default model";
    input.setAttribute("aria-label", what + ": model");
    const suggest = () => input.setAttribute("list", modelSuggestions(c.provider_id));
    suggest(); input.onfocus = () => { loadProviderModels(c.provider_id, false, true).then(suggest); suggest(); };
    input.oninput = () => { c.model = input.value.trim(); changed(); }; input.onchange = () => ModelCheck.refresh();
    select.onchange = () => { lists[role][i] = { provider_id: select.value, model: "" }; changed(); draw(); loadProviderModels(select.value); };
    line.append(el("span", `${i + 1}.`, "muted"), select, input,
      button("Up", `Try ${what} earlier`, () => { move(lists[role], i); changed(); draw(); }, i === 0),
      button("Remove", `Remove ${what}`, () => { lists[role].splice(i, 1); changed(); draw(); }), ModelCheck.tag(() => [select.value, input.value.trim()]));
    return line;
  }

  function turnBox(role) {
    const label = el("label", null, "check"), box = el("input");
    box.type = "checkbox"; box.checked = turns.has(role);
    box.onchange = () => { if (box.checked) turns.add(role); else turns.delete(role); changed(); };
    label.append(box, el("span", "Take turns: each part goes to the one with the most of its day left, and stays there"));
    return label;
  }

  function draw() {
    $("modelRoles").replaceChildren(...Object.entries(ROLES).map(([role, [name, none]]) => {
      const box = el("div", null, "order"), list = lists[role];
      box.append(el("b", name), ...list.map((c, i) => rung(role, c, i)));
      if (!list.length) box.append(el("small", none));
      box.append(button("Add a model", `Add a model for ${name}`, () => {
        const used = list.map((c) => c.provider_id), next = [LOCAL, ...providers.filter((p) => p.enabled).map((p) => p.provider_id)].find((id) => !used.includes(id)) || LOCAL;
        list.push({ provider_id: next, model: "" }); changed(); draw();
      }, list.length >= MAX));
      if (turns && ["tester", "contrarian"].includes(role) && list.length > 1) box.append(turnBox(role));
      return box;
    }));
  }

  function fill(settings) {
    stored = settings.role_models; storedTurns = settings.take_turns || [];
    turns = settings.take_turns ? new Set(storedTurns) : null; dirty = false;
    for (const role of Object.keys(ROLES)) lists[role] = (stored[role] || []).map((c) => ({ ...c }));
    draw();
  }

  const load = () => (loading = loading || read());
  async function read() {
    try {
      const settings = (await api("/config")).settings;
      allowed = settings.allowed_checks; defaults = settings.default_checks || [];
      fill(settings);
    } catch (err) { loading = null; draw(); say(/^404/.test(err.message) ? "Model lists need the updated coordinator." : PlanChat.problem(err), true); }
  }

  function fillWith(name) {
    const found = Choices.choose(name, facts());
    if (found.error) { say(found.error, true); return; }
    Object.assign(lists, structuredClone(found.role_models));
    if (turns) turns = new Set(found.take_turns);
    changed(); draw();
    say(`${Choices.NAMES[name][1]} ${found.left.length ? `Left out: ${found.left.join(", ")}. ` : ""}Press Save to use this. Planner, Critic and Assistant stay as they are.`);
  }
  $("modelChoices").append(...Object.entries(Choices.NAMES).map(([id, [name, about]]) => { const b = button(name, `${name}: ${about}`, () => fillWith(id)); b.title = about; return b; }));

  $("modelsSave").onclick = async () => {
    const bad = problem(lists);
    if (bad) { say(bad, true); return; }
    try {
      const view = await post("/config", request(lists, turns && [...turns]), "PATCH");
      rememberModels(Object.values(lists).flat().map((c) => c.model || "").filter(Boolean));
      fill(view.settings);
      say(["Saved. New runs and plans use these lists.", ...(view.warnings || []).map((w) => w.replace(/\.?$/, "."))].join(" "));
    } catch (err) { say(PlanChat.problem(err), true); }
  };
  let repos = [];
  const named = (ids) => repos.filter((r) => ids.includes(r.repo_id));
  const facts = () => ({ saved: stored, providers, checks: ModelCheck.all(), keyless: Settings.keyless() });
  root.ModelLists = { load, facts, draw: () => { if (loading) draw(); }, saved: () => stored, turns: () => storedTurns, dirty: () => dirty,
    know: (list) => { repos = list; },
    checks: (ids) => offeredChecks(named(ids), allowed), defaults: (ids) => startChecks(named(ids), defaults, allowed), canPlan: () => (stored.planner || []).length > 0 };
})(typeof window !== "undefined" ? window : globalThis);
