// Run presets. presetPlan is pure (testable under node); applyPreset writes the form.
// It never hardcodes a provider id: it only picks among the providers it is given, and
// only enabled ones, so a disabled legacy row is never chosen.
(function (root) {
  const ROLES = ["developer", "tester", "contrarian"];
  const FREE_KINDS = ["gemini", "groq", "openrouter"];  // openai_compat may not be free.

  function canRunAll(p) {
    const allowed = p.allowed_roles || [];
    return allowed.length === 0 || ROLES.every((r) => allowed.includes(r));
  }

  function pickFreeProvider(providers) {
    const usable = (providers || []).filter((p) => p.enabled && FREE_KINDS.includes(p.kind) && canRunAll(p));
    return usable.find((p) => p.free_only) || usable[0] || null;
  }

  function presetPlan(name, providers) {
    const all = (value) => Object.fromEntries(ROLES.map((r) => [r, value]));
    if (name === "local-heavy") return { backends: all("ollama"), chain_reviews: true, max_retries: 2 };
    if (name === "local-light") return { backends: all("ollama"), chain_reviews: false, max_retries: 1 };
    if (name === "free-cloud") {
      const found = pickFreeProvider(providers);
      if (!found) return { error: "No enabled free-tier provider (gemini, groq or openrouter) can run every role. Add or enable one first." };
      return { backends: all(found.provider_id), chain_reviews: true, max_retries: 2, provider_id: found.provider_id };
    }
    return { error: "Unknown preset." };
  }

  function applyRunPreset(name) {
    const plan = presetPlan(name, providers);
    if (plan.error) { showErr(plan.error); return; }
    for (const role of ROLES) { document.getElementById("backend_" + role).value = plan.backends[role]; resetModel(role); }
    document.getElementById("autoFanOut").checked = true;
    document.getElementById("chainReviews").checked = plan.chain_reviews;
    document.getElementById("maxRetries").value = plan.max_retries;
    clearFallbacks();  // "All local" must not quietly keep a cloud fallback.
    refreshModelSelects();
    if (plan.provider_id) loadProviderModels(plan.provider_id);
    showErr("");
  }

  const api_ = { ROLES, presetPlan, pickFreeProvider };
  if (typeof module !== "undefined" && module.exports) module.exports = api_;
  else Object.assign(root, { Presets: api_, applyRunPreset });
})(typeof window !== "undefined" ? window : globalThis);
