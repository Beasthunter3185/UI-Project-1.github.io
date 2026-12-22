// New-run form (Deploy tab). presets.js fills it for the three standard presets.
const showErr = (msg) => { $("err").textContent = msg; };

function hybridPreset() {  // Local developer, cloud reviewers. The standard presets have no mix.
  const cloud = Presets.pickFreeProvider(providers);
  if (!cloud) { showErr("Enable a free-tier provider first (Provider keys, below)."); return; }
  $("backend_developer").value = "ollama";
  $("backend_tester").value = $("backend_contrarian").value = cloud.provider_id;
  $("autoFanOut").checked = $("chainReviews").checked = true;
  ROLES.forEach(resetModel);
  clearFallbacks();
  refreshModelSelects();
  loadProviderModels(cloud.provider_id);
  showErr("");
}

async function createRun() {
  showErr("");
  const topic = $("topic").value.trim();
  if (!topic) { showErr("Describe the task first."); $("topic").focus(); return; }
  const startsNow = $("autoFanOut").checked;
  let body;
  try {
    body = { topic, auto_fan_out: startsNow, chain_reviews: $("chainReviews").checked,
             max_retries: parseInt($("maxRetries").value, 10) || 0, preferred_backend: "ollama",
             ...modelPlan(startsNow) };   // role_routing and role_models, see hierarchy.js.
  } catch (err) { showErr(err.message); return; }
  $("start").disabled = true;
  try {
    const run = await post("/runs", body);
    const used = [...Object.values(body.role_routing || {}), ...Object.values(body.role_models || {}).flat()];
    rememberModels(used.map((r) => r.model).filter(Boolean));
    refreshModelSelects();
    $("topic").value = "";
    App.pinned = false; App.runId = run.run_id;
    openTab("stage");
    await refreshAll();
  } catch (err) { showErr(err.message); }
  $("start").disabled = false;
}
