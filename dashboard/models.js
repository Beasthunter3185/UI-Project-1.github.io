// Which models each provider and PC offers. The lists themselves are in model-lists.js.
let providers = [];   // Latest GET /providers. Shared by the scripts below.

// ---- Model choices ----------------------------------------------------------
const MODEL_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/;   // Same rule as the coordinator.
// provider_id -> { models, warnings, error, loading } from GET /providers/{id}/models.
// Nothing is hardcoded: model ids retire, so the list always comes from the provider.
const liveModels = {};
const STORE_KEY = "acc.models";
let ollamaTags = [];          // From dashboard/server.py /ollama/tags (optional).
let nodeModels = [];          // active_model reported by nodes, see noteNodeModels.
const effectiveModel = {};    // provider_id -> default_model after a runtime change.

function recentModels() {
  try {
    const list = JSON.parse(localStorage.getItem(STORE_KEY) || "[]");
    return Array.isArray(list) ? list.filter((m) => typeof m === "string" && MODEL_RE.test(m)) : [];
  } catch (e) { return []; }
}
function rememberModels(used) {
  const merged = [...used.filter((m) => MODEL_RE.test(m)), ...recentModels()];
  try { localStorage.setItem(STORE_KEY, JSON.stringify([...new Set(merged)].slice(0, 20))); } catch (e) {}
}
const providerById = (id) => providers.find((p) => p.provider_id === id);
const defaultModelOf = (id) => effectiveModel[id] || (providerById(id) || {}).default_model || "";

// Groups of [label, models] for one backend choice ("ollama" or a provider_id).
function modelGroups(backend) {
  const groups = [];
  if (backend === "ollama") {
    groups.push(["Ollama (this PC)", [...new Set([...ollamaTags, ...nodeModels])]]);
  } else {
    groups.push(["Provider default", defaultModelOf(backend) ? [defaultModelOf(backend)] : []]);
    groups.push(["Live from provider", (liveModels[backend] || {}).models || []]);
  }
  groups.push(["Recent (incl. Hugging Face IDs)", recentModels()]);
  return groups;
}

// Ids the browser can suggest while typing. One list per provider, shared by every field for it.
function modelSuggestions(provider) {
  const id = "models_" + provider;
  let list = document.getElementById(id);
  if (!list) { list = el("datalist"); list.id = id; document.body.append(list); }
  const names = [...new Set(modelGroups(provider).flatMap(([, models]) => models))];
  if (names.join() !== [...list.children].map((o) => o.value).join()) list.replaceChildren(...names.map((m) => new Option(m, m)));
  return id;
}

// Fetch the live catalog for a provider; on failure the default and recent ones stay usable.
// once: only if it was not read yet.
async function loadProviderModels(id, refresh = false, once = false) {
  if (!id || id === "ollama" || !providerById(id) || (once && liveModels[id])) return;
  const entry = liveModels[id] = { ...(liveModels[id] || {}), loading: true, error: "" };
  showModelStatus();
  try {
    const r = await api(`/providers/${encodeURIComponent(id)}/models${refresh ? "?refresh=true" : ""}`);
    Object.assign(entry, { models: (r.models || []).filter((m) => MODEL_RE.test(m)), warnings: r.warnings || [], cached: !!r.cached, error: "" });
    if (r.default_model) effectiveModel[id] = r.default_model;
  } catch (e) {
    entry.error = String(e.message || e).slice(0, 160);   // Keeps the last good list, if any.
  }
  entry.loading = false;
  refreshModelSelects();
}
function refreshProviderModels() { for (const p of providers) if (p.enabled) loadProviderModels(p.provider_id, true); }
function refreshModelSelects() {
  for (const list of document.querySelectorAll("datalist[id^=models_]")) modelSuggestions(list.id.slice(7));
  showModelStatus(); ModelCheck.refresh();
}
function showModelStatus() {
  const parts = [];
  for (const [id, e] of Object.entries(liveModels)) {
    const p = providerById(id);
    if (!p) continue;
    let t = `${p.label}: `;
    if (e.loading) t += "loading models...";
    else if (e.error) t += `live list unavailable (${e.error}); type a model id`;
    else t += `${(e.models || []).length} live models${e.cached ? " (cached)" : ""}`;
    if (!e.loading && (e.warnings || []).length) t += ` - ${e.warnings.join("; ")}`;
    parts.push(t);
  }
  $("modelStatus").textContent = parts.join(" | ");
}

async function loadOllamaTags() {
  try {
    const r = await fetch("/ollama/tags").then((x) => x.json());
    ollamaTags = Array.isArray(r.models) ? r.models.filter((m) => MODEL_RE.test(m)) : [];
  } catch (e) { ollamaTags = []; }
  refreshModelSelects();
}

// Called on every poll; does something only when a node reports a different model.
function noteNodeModels(nodes) {
  const seen = [...new Set(nodes.map((n) => n.active_model).filter((m) => m && MODEL_RE.test(m)))];
  if (seen.join("|") === nodeModels.join("|")) return;
  nodeModels = seen;
  refreshModelSelects();
}
