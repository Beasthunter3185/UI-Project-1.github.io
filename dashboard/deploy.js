// New-run form (Deploy tab). presets.js fills it for the three standard presets.
const showErr = (msg) => { $("err").textContent = msg; };

function hybridPreset() {  // Local developer, cloud reviewers. The standard presets have no mix.
  const cloud = Presets.pickFreeProvider(providers);
  if (!cloud) { showErr("Enable a free-tier provider first (Provider keys, below)."); return; }
  $("backend_developer").value = "ollama";
  $("backend_tester").value = $("backend_contrarian").value = cloud.provider_id;
  $("autoFanOut").checked = $("chainReviews").checked = true;
  refreshModelSelects();
  loadProviderModels(cloud.provider_id);
  showErr("");
}

function roleRouting() {
  const out = {};
  for (const role of ROLES) {
    const value = $("backend_" + role).value, model = chosenModel(role);
    const route = value === "ollama" ? { preferred_backend: "ollama" } : { provider_id: value };
    if (model) route.model = model;
    out[role] = route;
  }
  return out;
}

async function createRun() {
  showErr("");
  const topic = $("topic").value.trim();
  if (!topic) { showErr("Describe the task first."); $("topic").focus(); return; }
  const body = {
    topic, auto_fan_out: $("autoFanOut").checked, chain_reviews: $("chainReviews").checked,
    max_retries: parseInt($("maxRetries").value, 10) || 0,
    preferred_backend: "ollama", role_routing: roleRouting(),
  };
  $("start").disabled = true;
  try {
    const run = await post("/runs", body);
    rememberModels(Object.values(body.role_routing).map((r) => r.model).filter(Boolean));
    refreshModelSelects();
    $("topic").value = "";
    App.pinned = false; App.runId = run.run_id;
    openTab("stage");
    await refreshAll();
  } catch (err) { showErr(err.message); }
  $("start").disabled = false;
}
