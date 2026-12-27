// Private, Mixed, Fast: three ready-made answers to "which models do the work". Pure; model-lists.js
// fills the saved lists with them, build.js and plan-draft.js use one for a single run.
// Never names a provider itself: it only picks among the enabled free ones it is given.
(function (root) {
  const LOCAL = "ollama", ROLES = ["developer", "tester", "contrarian"], REVIEWERS = ["tester", "contrarian"], MAX = 5;
  const FREE_KINDS = ["gemini", "groq", "openrouter"];  // openai_compat may not be free.
  const NAMES = {
    private: ["Private", "Everything runs on your PCs."],
    mixed: ["Mixed", "Your PC writes, free cloud models review in turns, and your PC steps in when they cannot."],
    fast: ["Fast", "Free cloud models do the work wherever allowed, and your PC steps in when they cannot."],
  };
  const free = (p) => p.enabled && FREE_KINDS.includes(p.kind) && (p.kind !== "openrouter" || p.free_only);
  const allowed = (p, role) => !(p.allowed_roles || []).length || p.allowed_roles.includes(role);
  const key = (c) => c.provider_id + " " + (c.model || "");

  // facts: { saved: lists per role, providers, checks: GET /model-checks, keyless: provider ids }
  function cloud(role, facts, left) {
    const mine = (facts.saved[role] || []).filter((c) => c.provider_id !== LOCAL), out = [];
    for (const p of facts.providers.filter((x) => free(x) && allowed(x, role))) {
      const wanted = mine.filter((c) => c.provider_id === p.provider_id);
      for (const c of wanted.length ? wanted : [{ provider_id: p.provider_id }]) {
        if ((facts.keyless || []).includes(p.provider_id)) { left.add(`${p.label} (no key)`); continue; }
        const model = c.model || p.default_model, test = facts.checks.find((t) => t.provider_id === p.provider_id && t.model === model);
        if (test && test.status === "failed") left.add(`${p.label}, ${model} (failed its test)`);
        else if (!out.some((o) => key(o) === key(c))) out.push({ choice: c, passed: !!test && test.status === "passed" });
      }
    }
    return out.sort((a, b) => b.passed - a.passed).map((o) => o.choice).slice(0, MAX - 1);
  }
  // Your own Ollama models for the role if you saved any, else each PC's default model.
  function local(role, facts) {
    const mine = (facts.saved[role] || []).filter((c) => c.provider_id === LOCAL);
    return mine.length ? mine : [{ provider_id: LOCAL }];
  }

  // { role_models, take_turns, left: [names], error }. onPc: roles that must stay on the PC.
  function choose(name, facts, onPc = []) {
    const left = new Set(), role_models = {};
    for (const role of ROLES) {
      const wants = name === "fast" || (name === "mixed" && role !== "developer");
      role_models[role] = [...(wants && !onPc.includes(role) ? cloud(role, facts, left) : []), ...local(role, facts)].slice(0, MAX);
    }
    const any = ROLES.some((r) => role_models[r].some((c) => c.provider_id !== LOCAL));
    const error = name === "private" || any ? "" : "No free cloud model can be used. Add or enable a provider under Settings, Provider keys.";
    return { role_models, left: [...left], error,
             take_turns: REVIEWERS.filter((r) => role_models[r].filter((c) => c.provider_id !== LOCAL).length > 1) };
  }

  // Which choices a repo allows. Its developer always works on the PC (repos.check_cloud).
  function forRepos(repos) {
    const kept = repos.filter((r) => !r.allow_cloud_review).map((r) => r.name);
    return { onlyPrivate: kept.length > 0, onPc: repos.length ? ["developer"] : [],
             why: kept.length ? `Only Private: ${kept.join(", ")} does not allow cloud reviewers.` : "" };
  }

  // One line per role: "tester: Groq or Gemini, in turns, then your PC".
  function describe(lists, turns, label) {
    return ROLES.map((role) => {
      const list = lists[role] || [], names = list.map((c) => label(c.provider_id) + (c.model ? ` (${c.model})` : ""));
      if (!list.length) return `${role}: your PC`;
      const cut = names.length - (list[names.length - 1].provider_id === LOCAL && names.length > 1 ? 1 : 0);
      if (!turns.includes(role) || cut < 2) return `${role}: ${names.join(", then ")}`;
      return `${role}: ${names.slice(0, cut).join(" or ")}, in turns` + (cut < names.length ? `, then ${names[cut]}` : "");
    });
  }

  const api_ = { NAMES, ROLES, choose, forRepos, describe };
  if (typeof module !== "undefined" && module.exports) { module.exports = api_; return; }

  // --- page: a "Models" select with a line under it ------------------------------
  // get(): the repos of the work. value(): what to send, {} for the saved lists; throws a reason.
  function picker(get) {
    const box = el("div"), label = el("label", "Models"), select = el("select"), note = el("small");
    select.add(new Option("As saved in Settings", ""));
    for (const [id, [name]] of Object.entries(NAMES)) select.add(new Option(name, id));
    label.append(select); box.append(label, note);
    const label_ = (id) => (id === LOCAL ? "your PC" : (providerById(id) || {}).label || "a removed provider");
    function draw() {
      const rules = forRepos(get());
      for (const o of select.options) o.disabled = rules.onlyPrivate && o.value !== "private";
      if (rules.onlyPrivate) select.value = "private";
      const found = select.value ? choose(select.value, ModelLists.facts(), rules.onPc) : { role_models: ModelLists.saved(), take_turns: ModelLists.turns(), left: [], error: "" };
      const text = [rules.why, found.error || describe(found.role_models, found.take_turns, label_).join(". ") + ".",
        found.left.length ? `Left out: ${found.left.join(", ")}.` : ""].filter(Boolean).join(" ");
      if (note.textContent !== text) note.textContent = text;
      return found;
    }
    select.onchange = draw; draw();
    return { box, draw, value() {
      const found = draw();
      if (found.error) throw new Error(found.error);
      return select.value ? { role_models: found.role_models, take_turns: found.take_turns } : {};
    } };
  }
  root.Choices = { ...api_, picker };
})(typeof window !== "undefined" ? window : globalThis);
