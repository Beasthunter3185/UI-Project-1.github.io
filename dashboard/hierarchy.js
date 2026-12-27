// Model order per role (Deploy tab). The routing table holds each role's first choice; this adds
// the ones to try after it, and saves the whole order as the default (PATCH /config).
(function (root) {
  const LOCAL = "ollama", MAX = 5;  // MAX counts the first choice too, like the coordinator.
  const RUN_ROLES = ["developer", "tester", "contrarian"];

  // --- pure (tested under node) -------------------------------------------------
  const choice = (provider_id, model) => (model ? { provider_id, model } : { provider_id });

  // How a new run is told its models. A role with one choice keeps the older role_routing form,
  // which every coordinator accepts. Without a first task the run waits for a sub-loop plan, and
  // only role_models reaches sub-loops, so then every role is sent that way.
  function runModels(first, later, startsNow, supported) {
    const out = { role_routing: {}, role_models: {} };
    for (const role of RUN_ROLES) {
      const list = [first[role], ...(later[role] || [])];
      if (supported && (list.length > 1 || !startsNow)) out.role_models[role] = list;
      else out.role_routing[role] = first[role].provider_id === LOCAL
        ? { preferred_backend: LOCAL, ...(first[role].model ? { model: first[role].model } : {}) } : first[role];
    }
    for (const key of Object.keys(out)) if (!Object.keys(out[key]).length) delete out[key];
    return out;
  }

  // "" if the order can be sent, else what is wrong with it.
  function orderProblem(first, later) {
    for (const role of RUN_ROLES) {
      const seen = new Set();
      for (const c of [first[role], ...(later[role] || [])]) {
        const key = JSON.stringify([c.provider_id, c.model || ""]);
        if (seen.has(key)) return `${role}: the same model is listed twice.`;
        seen.add(key);
        if (c.model && !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(c.model)) return `${role}: "${c.model}" is not a model id.`;
      }
    }
    return "";
  }

  // Saved lists as form values. Entries whose provider is gone or disabled are left out and named.
  function fromSaved(saved, providers) {
    const usable = new Set([LOCAL, ...providers.filter((p) => p.enabled).map((p) => p.provider_id)]);
    const first = {}, later = {}, dropped = [];
    for (const role of RUN_ROLES) {
      const all = saved[role] || [], list = all.filter((c) => usable.has(c.provider_id));
      if (list.length < all.length) dropped.push(role);
      if (list.length) { first[role] = list[0]; later[role] = list.slice(1); }
    }
    return { first, later, dropped };
  }

  const pure = { runModels, orderProblem, fromSaved, choice, MAX };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const later = Object.fromEntries(RUN_ROLES.map((r) => [r, []]));
  let supported = false, saved = {}, turns = null, savedTurns = [];  // turns: a Set, or null on an older coordinator.
  const say = (text, bad) => { $("orderMsg").textContent = text; $("orderMsg").className = bad ? "err" : "muted"; };
  const firstOf = (role) => choice($("backend_" + role).value, chosenModel(role));
  const firsts = () => Object.fromEntries(RUN_ROLES.map((r) => [r, firstOf(r)]));

  function setFirst(role, c) {
    $("backend_" + role).value = c.provider_id;
    const select = $("modelsel_" + role), input = $("model_" + role);
    resetModel(role);
    fillModelSelect(role);
    if (c.model && [...select.options].some((o) => o.value === c.model)) select.value = c.model;
    else if (c.model) { select.value = "__custom__"; select.dataset.custom = "1"; input.value = c.model; }
    onModelVisibility(role);
    loadProviderModels(c.provider_id);
  }

  // Ids the browser can suggest while typing. Shared by every later row of one provider.
  function suggestions(provider) {
    const id = "models_" + provider;
    let list = document.getElementById(id);
    if (!list) { list = el("datalist"); list.id = id; document.body.append(list); }
    const names = modelGroups(provider).flatMap(([, models]) => models);
    list.replaceChildren(...[...new Set(names)].map((m) => new Option(m, m)));
    return id;
  }

  function button(text, label, action, off) {
    const b = el("button", text);
    b.type = "button"; b.setAttribute("aria-label", label); b.disabled = !!off; b.onclick = action;
    return b;
  }

  function rung(role, c, i) {
    const line = el("div", null, "rung"), select = el("select"), input = el("input");
    select.setAttribute("aria-label", `${role}, choice ${i + 2}: runs on`);
    select.add(new Option("ollama (local)", LOCAL));
    for (const p of providers) if (p.enabled) select.add(new Option(`${p.label} - ${p.kind}`, p.provider_id));
    select.value = c.provider_id;
    if (select.selectedIndex < 0) { select.add(new Option("not available", c.provider_id)); select.value = c.provider_id; }
    input.value = c.model || ""; input.placeholder = "default model";
    input.setAttribute("aria-label", `${role}, choice ${i + 2}: model`);
    input.setAttribute("list", suggestions(c.provider_id));
    select.onchange = () => { later[role][i] = choice(select.value, ""); render(); loadProviderModels(select.value).then(() => suggestions(select.value)); };
    input.onfocus = () => suggestions(c.provider_id);
    input.oninput = () => { later[role][i] = choice(c.provider_id, input.value.trim()); };
    input.onchange = () => ModelCheck.refresh();
    const up = button("Up", `Try choice ${i + 2} for ${role} earlier`, () => {
      const me = later[role][i];
      if (i) { later[role][i] = later[role][i - 1]; later[role][i - 1] = me; }
      else { later[role][0] = firstOf(role); setFirst(role, me); }
      render();
    });
    const drop = button("Remove", `Remove choice ${i + 2} for ${role}`, () => { later[role].splice(i, 1); render(); });
    line.append(el("span", `${i + 2}.`, "muted"), select, input, up, drop, ModelCheck.tag(() => [select.value, input.value.trim()]));
    return line;
  }

  function turnBox(role) {
    const label = el("label", null, "check"), box = el("input");
    box.type = "checkbox"; box.checked = turns.has(role);
    box.onchange = () => { if (box.checked) turns.add(role); else turns.delete(role); };
    label.append(box, " Take turns: each part goes to the one with the most of its day left, and stays there");
    return label;
  }

  function render() {
    $("orderRoles").replaceChildren(...RUN_ROLES.map((role) => {
      const box = el("div", null, "order");
      const add = button("Add fallback", `Add a fallback model for ${role}`, () => {
        const used = [firstOf(role), ...later[role]].map((c) => c.provider_id);
        const next = [...providers.filter((p) => p.enabled).map((p) => p.provider_id), LOCAL].find((id) => !used.includes(id));
        later[role].push(choice(next || LOCAL, ""));
        if (next && next !== LOCAL) loadProviderModels(next);
        render();
      }, !supported || later[role].length + 1 >= MAX);
      box.append(el("b", role), ...later[role].map((c, i) => rung(role, c, i)), add);
      if (turns && role !== "developer" && later[role].length) box.append(turnBox(role));
      return box;
    }));
    const total = RUN_ROLES.reduce((sum, r) => sum + later[r].length, 0);  // Seen while folded.
    $("orderCount").textContent = total ? `(${total} set)` : "(none)";
    $("saveOrder").disabled = $("useOrder").disabled = !supported;
  }

  function clearFallbacks() { if (turns) turns.clear(); for (const role of RUN_ROLES) later[role] = []; say(""); render(); }

  function useSaved() {
    const form = fromSaved(saved, providers);
    if (turns) turns = new Set(savedTurns);
    for (const role of RUN_ROLES) if (form.first[role]) { setFirst(role, form.first[role]); later[role] = form.later[role]; }
    render();
    const any = Object.keys(form.first).length;
    say(form.dropped.length ? `Some saved models for ${form.dropped.join(", ")} are not available and were left out.`
      : any ? "Using your saved model order." : "No model order is saved yet.", form.dropped.length > 0);
  }

  // Once, after the providers are known. An older coordinator has no /config.
  async function loadSavedModels() {
    try {
      const view = await api("/config");
      supported = true; saved = view.settings.role_models;
      if (view.settings.take_turns) { savedTurns = view.settings.take_turns; turns = new Set(savedTurns); }
      if (RUN_ROLES.some((r) => saved[r])) useSaved(); else render();
    } catch (err) {
      render();
      say(/^404/.test(err.message) ? "Fallback models need the updated coordinator." : "Could not read the saved model order.");
    }
  }

  async function saveOrder() {
    const problem = orderProblem(firsts(), later);
    if (problem) { say(problem, true); return; }
    const role_models = Object.fromEntries(RUN_ROLES.map((r) => [r, [firstOf(r), ...later[r]]]));
    try {
      const view = await post("/config", { role_models, ...sentTurns() }, "PATCH");
      saved = view.settings.role_models; savedTurns = view.settings.take_turns || [];
      say(["Saved as the default order. It applies to new runs that do not choose their own models.", ...(view.warnings || [])].join(" "));
    } catch (err) { say(err.message, true); }
  }

  const sentTurns = () => (turns ? { take_turns: [...turns].filter((r) => later[r].length) } : {});
  const modelPlan = (startsNow) => {
    const problem = orderProblem(firsts(), later);
    if (problem) throw new Error(problem);
    return { ...runModels(firsts(), later, startsNow, supported), ...sentTurns() };
  };
  Object.assign(root, { modelPlan, clearFallbacks, loadSavedModels, modelSuggestions: suggestions, renderFallbacks: render, saveOrder, useSavedOrder: useSaved });
})(typeof window !== "undefined" ? window : globalThis);
