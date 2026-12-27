// Plan tab: which models write and criticise plans, in the order they are tried.
(function (root) {
  const MAX = 5, ROLES = { planner: "Planner", critic: "Critic" };

  // --- pure (tested under node) -------------------------------------------------
  // An empty list clears the role: critiques then use the planner's list.
  const request = (lists) => ({ role_models: Object.fromEntries(Object.keys(ROLES).map((role) => [role,
    lists[role].map((c) => (c.model ? { provider_id: c.provider_id, model: c.model } : { provider_id: c.provider_id }))])) });
  const move = (list, i) => { [list[i - 1], list[i]] = [list[i], list[i - 1]]; };

  // What a new part has ticked: the saved defaults, else pytest. Without a repo nothing is run.
  const startChecks = (repo, defaults, allowed) => (!repo ? [] : defaults.length ? defaults : allowed.filter((c) => c === "pytest"));

  const pure = { request, move, startChecks };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const lists = { planner: [], critic: [] };
  let defaults = [], saved = [];  // Default checks, and the planner list as it is saved.
  let allowed = [];  // The checks a part may ask for (saved setting).
  let loading = null;  // Read once: polls must not replace what is being edited.
  const say = (text, bad) => { $("planModelsMsg").textContent = text; $("planModelsMsg").className = bad ? "err" : "muted"; };

  function button(text, label, action, off) {
    const b = el("button", text);
    b.type = "button"; b.setAttribute("aria-label", label); b.disabled = !!off; b.onclick = action;
    return b;
  }

  function rung(role, c, i) {
    const line = el("div", null, "rung"), select = el("select"), input = el("input"), what = `${ROLES[role]}, choice ${i + 1}`;
    select.setAttribute("aria-label", what + ": runs on");
    select.add(new Option("ollama (local)", "ollama"));
    for (const p of providers) if (p.enabled) select.add(new Option(`${p.label} - ${p.kind}`, p.provider_id));
    select.value = c.provider_id;
    if (select.selectedIndex < 0) { select.add(new Option("not available", c.provider_id)); select.value = c.provider_id; }
    input.value = c.model || ""; input.placeholder = "default model";
    input.setAttribute("aria-label", what + ": model");
    const suggest = () => input.setAttribute("list", modelSuggestions(c.provider_id));
    suggest(); input.onfocus = suggest;
    input.oninput = () => { c.model = input.value.trim(); }; input.onchange = () => ModelCheck.refresh();
    select.onchange = () => {
      lists[role][i] = { provider_id: select.value, model: "" };
      draw();
      loadProviderModels(select.value).then(() => modelSuggestions(select.value));
    };
    line.append(el("span", `${i + 1}.`, "muted"), select, input,
      button("Up", `Try ${what} earlier`, () => { move(lists[role], i); draw(); }, i === 0),
      button("Remove", `Remove ${what}`, () => { lists[role].splice(i, 1); draw(); }), ModelCheck.tag(() => [select.value, input.value.trim()]));
    return line;
  }

  function draw() {
    $("planRoles").replaceChildren(...Object.keys(ROLES).map((role) => {
      const box = el("div", null, "order"), list = lists[role];
      box.append(el("b", ROLES[role]), ...list.map((c, i) => rung(role, c, i)));
      if (!list.length) box.append(el("small", role === "critic" ? "None: the planner's models are used." : "None: models cannot answer yet. You can still write the plan yourself."));
      box.append(button("Add a model", `Add a model for ${ROLES[role]}`, () => { list.push({ provider_id: "ollama", model: "" }); draw(); }, list.length >= MAX));
      return box;
    }));
  }

  const count = () => { $("planModelsCount").textContent = lists.planner.length ? `(${lists.planner.length} set)` : "(none set)"; };

  function fill(stored) {
    saved = stored.planner || [];
    for (const role of Object.keys(ROLES)) lists[role] = (stored[role] || []).map((c) => ({ ...c }));
    draw(); count();
  }

  const load = () => (loading = loading || read());
  async function read() {
    try {
      const settings = (await api("/config")).settings;
      allowed = settings.allowed_checks; defaults = settings.default_checks || [];
      fill(settings.role_models);
      if (!saved.length) $("planModels").open = true;  // Nothing can answer until this is set.
    } catch (err) { loading = null; say(PlanChat.problem(err), true); }
  }

  $("planModelsSave").onclick = async () => {
    try {
      const view = await post("/config", request(lists), "PATCH");
      fill(view.settings.role_models);
      say(["Saved.", ...(view.warnings || [])].join(" "));
    } catch (err) { say(PlanChat.problem(err), true); }
  };
  root.PlanModels = { load, checks: () => allowed, defaults: (repo) => startChecks(repo, defaults, allowed), canPlan: () => saved.length > 0 };
})(typeof window !== "undefined" ? window : globalThis);
