// Provider keys (Settings tab).
// Credentials are write-only and live in coordinator memory.
// Model ids retire without notice, so only ids that
// scripts/check_provider_catalogs.py still finds live belong here; "" means "pick one
// from the live catalog" (Gemini ids churned fastest). The URLs mirror
// coordinator/providers.py DEFAULT_URLS and stay visible and editable.
const PRESETS = {
  gemini: { kind: "gemini", label: "Gemini Flash", url: "https://generativelanguage.googleapis.com/v1beta", model: "" },
  groq: { kind: "groq", label: "Groq", url: "https://api.groq.com/openai/v1", model: "llama-3.1-8b-instant" },
  openrouter: { kind: "openrouter", label: "OpenRouter", url: "https://openrouter.ai/api/v1", model: "openrouter/free", free_only: true },
  openai_compat: { kind: "openai_compat", label: "OpenAI-compatible", url: "", model: "" },
};
const knownUrls = () => Object.values(PRESETS).map((x) => x.url).filter(Boolean);
const provMsg = (msg, bad) => { $("provMsg").textContent = msg; $("provMsg").className = bad ? "err" : "muted"; };

function renderProviderSelect() {
  const sel = $("provSel"), keep = sel.value;
  sel.replaceChildren();
  sel.add(new Option("+ new provider", ""));
  for (const p of providers) sel.add(new Option(`${p.label} (${p.kind})${p.enabled ? "" : " [disabled]"}`, p.provider_id));
  sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "";
}

function applyPreset() {
  const p = PRESETS[$("provPreset").value];
  if (!p) return;
  $("provLabel").value = p.label; $("provKind").value = p.kind;
  $("provUrl").value = p.url; $("provModel").value = p.model;   // Always shown, still editable.
  $("provFree").checked = !!p.free_only; showFreeToggle();
}

// Switching kind by hand fills that kind's URL, unless the user typed their own host.
function onKindChange() {
  const url = $("provUrl").value.trim();
  if (!url || knownUrls().includes(url)) $("provUrl").value = (PRESETS[$("provKind").value] || {}).url || "";
  $("provFree").checked = $("provKind").value === "openrouter"; showFreeToggle();
}

function setBadge(cfg) {
  const b = $("provBadge");
  b.textContent = cfg ? `configured: ${cfg.configured ? "yes" : "no"}, source: ${cfg.source}` : "configured: no, source: none";
}

// free_only exists for openrouter only; the server refuses it for other kinds.
const showFreeToggle = () => { $("provFreeRow").hidden = $("provKind").value !== "openrouter"; };

function showEnable(p) {
  $("provEnable").hidden = !p;
  if (p) $("provEnable").textContent = p.enabled ? "Disable" : "Enable";
}

async function selectProvider() {
  const id = $("provSel").value;
  $("provKey").value = "";
  showEnable(providerById(id)); ModelCheck.refresh();
  if (!id) { setBadge(null); $("provDayR").value = $("provDayT").value = ""; return; }
  try {
    const cfg = await api(`/providers/${encodeURIComponent(id)}/config`);
    const p = providerById(id) || {};
    $("provLabel").value = p.label || ""; $("provKind").value = cfg.kind;
    $("provUrl").value = cfg.base_url; $("provModel").value = cfg.default_model;
    $("provFree").checked = !!p.free_only; showFreeToggle();
    $("provDayR").value = p.daily_requests || ""; $("provDayT").value = p.daily_tokens || "";
    effectiveModel[id] = cfg.default_model; refreshModelSelects();
    setBadge(cfg); provMsg(""); ModelCheck.refresh();
  } catch (err) { provMsg(err.message, true); }
}

// The requests a save makes, in order. Pure, so tests can check that saving an existing
// provider never sends `enabled`: a row that was disabled on purpose stays disabled.
function savePlan(form, existing) {
  const openrouter = form.kind === "openrouter", steps = [];
  if (!existing) {
    const body = { label: form.label || "provider", kind: form.kind, default_model: form.model };
    if (form.url) body.base_url = form.url;
    if (openrouter) body.free_only = form.free;
    for (const [name, value] of Object.entries(form.day || {})) if (value) body[name] = value;
    steps.push({ method: "POST", path: "", body });
  } else if (openrouter && form.free !== !!existing.free_only) {
    // The stored default must fit the new policy, so both go in one request.
    steps.push({ method: "PATCH", path: "/{id}", body: { free_only: form.free, ...(form.model ? { default_model: form.model } : {}) } });
  }
  const day = Object.entries(existing ? form.day || {} : {}).filter(([name, value]) => value !== (existing[name] || 0));
  if (day.length) steps.push({ method: "PATCH", path: "/{id}", body: Object.fromEntries(day) });  // 0: no limit.
  const cfg = {};
  if (form.key) cfg.api_key = form.key;
  if (form.key && form.url) cfg.base_url = form.url;   // A new host must come with the key.
  if (form.model) cfg.default_model = form.model;
  steps.push({ method: "PUT", path: "/{id}/config", body: cfg });
  return steps;
}

// Why enabling this row deserves a second look, or "" if it does not.
function enableWarning(p, all) {
  const rivals = all.filter((x) => x.enabled && x.kind === p.kind && x.provider_id !== p.provider_id && x.created_at > p.created_at);
  const notes = [];
  if (rivals.length) notes.push(`It is older than "${rivals[0].label}", so automatic ${p.kind} selection would switch to it.`);
  if (p.kind === "openrouter" && !p.free_only) notes.push("It is not limited to free models.");
  return notes.join(" ");
}

async function reloadProviders(id) {
  providers = await api("/providers");
  renderProviderSelect();
  if (id != null) $("provSel").value = id;
  showEnable(providerById($("provSel").value));
  ModelLists.draw(); Settings.stale();
}

async function saveProvider() {
  const existing = providerById($("provSel").value);
  const form = { label: $("provLabel").value.trim(), kind: existing ? existing.kind : $("provKind").value, url: $("provUrl").value.trim(),
                 model: $("provModel").value.trim(), key: $("provKey").value, free: $("provFree").checked,
                 day: { daily_requests: Math.max(0, parseInt($("provDayR").value, 10) || 0), daily_tokens: Math.max(0, parseInt($("provDayT").value, 10) || 0) } };
  if (!existing && !form.model) { provMsg("A new provider needs a default model. Use a current id; after saving, Read the model names again (under Models) lists the live ones.", true); return; }
  if (form.kind === "openrouter" && !form.free && (!existing || existing.free_only)
      && !confirm("Allow paid OpenRouter models for this provider? Runs could then cost money.")) return;
  let id = existing && existing.provider_id, saved = null;
  try {
    for (const step of savePlan(form, existing)) {
      saved = await post("/providers" + step.path.replace("{id}", encodeURIComponent(id)), step.body, step.method);
      id = id || saved.provider_id;
    }
    $("provKey").value = "";   // The key goes out once and the field is wiped.
    effectiveModel[id] = saved.default_model;   // The runtime default, not the stored one.
    await reloadProviders(id);
    loadProviderModels(id, true);               // A new key may unlock a different list.
    setBadge(saved);
    provMsg(providerById(id).enabled ? "Saved." : "Saved. This provider is still disabled.");
  } catch (err) {
    provMsg(err.message, true);
    if (id && !existing) await reloadProviders(id).catch(() => {});   // Created, but its settings failed.
  }
}

async function toggleProvider() {
  const p = providerById($("provSel").value);
  if (!p) return;
  if (!p.enabled) {
    const why = enableWarning(p, providers);
    if (!confirm(`Enable provider "${p.label}"?${why ? " " + why : ""}`)) return;
  }
  try {
    await post(`/providers/${encodeURIComponent(p.provider_id)}`, { enabled: !p.enabled }, "PATCH");
    await reloadProviders(p.provider_id);
    provMsg(p.enabled ? "Disabled. Its queued tasks wait until it is enabled again." : "Enabled.");
  } catch (err) { provMsg(err.message, true); }
}

async function testProvider() {
  const id = $("provSel").value;
  if (!id) { provMsg("Pick a saved provider first.", true); return; }
  try {
    const r = await post(`/providers/${encodeURIComponent(id)}/test`, {});
    provMsg(`${r.ok ? "OK" : "Failed"}: ${r.detail}${r.status_code ? " (HTTP " + r.status_code + ")" : ""}`, !r.ok);
  } catch (err) { provMsg(err.message, true); }
}

async function clearKey() {
  const id = $("provSel").value;
  if (!id) return;
  try {
    await api(`/providers/${encodeURIComponent(id)}/credentials`, { method: "DELETE" });
    $("provKey").value = "";
    Settings.stale(); setBadge(await api(`/providers/${encodeURIComponent(id)}/config`));
    provMsg("Runtime key cleared.");
  } catch (err) { provMsg(err.message, true); }
}

async function deleteProvider() {
  const id = $("provSel").value;
  if (!id) { provMsg("Pick a saved provider first.", true); return; }
  const p = providerById(id) || {};
  if (!confirm(`Delete provider "${p.label || id}"? Its saved key and runtime key are removed.`)) return;
  try {
    const r = await api(`/providers/${encodeURIComponent(id)}`, { method: "DELETE" });
    const notes = ["Provider deleted."];
    if (r.runtime_key_cleared) notes.push("Runtime key cleared.");
    if (r.stored_key_deleted) notes.push("Stored key deleted.");
    if (r.env_backed_unchanged) notes.push("The server's environment key is unchanged and still applies to other providers of this kind, and after a restart.");
    await reloadProviders("");
    selectProvider();
    provMsg(notes.join(" "));
  } catch (err) { provMsg(err.message, true); }
}

if (typeof module !== "undefined" && module.exports) module.exports = { savePlan, enableWarning };
