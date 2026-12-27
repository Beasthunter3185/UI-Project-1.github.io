// Role routing table and model choices for the run form (Deploy tab).
const ROLES = ["developer", "tester", "contrarian"];
let providers = [];   // Latest GET /providers. Shared with presets.js and providers.js.

function backendSelect(role) {
  const sel = document.createElement("select");
  sel.id = "backend_" + role;
  sel.add(new Option("ollama (local)", "ollama"));
  for (const p of providers) {
    if (p.enabled) sel.add(new Option(`${p.label} - ${p.kind}`, p.provider_id));
  }
  return sel;
}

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

// Rebuild one role's model <select>, keeping the choice when it is still offered.
function fillModelSelect(role) {
  const sel = document.getElementById("modelsel_" + role);
  const input = document.getElementById("model_" + role);
  const before = sel.dataset.custom === "1" ? "__custom__" : sel.value;
  const backend = document.getElementById("backend_" + role).value;
  sel.replaceChildren();
  sel.add(new Option(backend === "ollama" ? "worker default" : "provider default", ""));
  const seen = new Set();
  for (const [label, models] of modelGroups(backend)) {
    const fresh = models.filter((m) => !seen.has(m));
    if (!fresh.length) continue;
    const group = document.createElement("optgroup");
    group.label = label;
    for (const m of fresh) { seen.add(m); group.appendChild(new Option(m, m)); }   // textContent-safe
    sel.appendChild(group);
  }
  sel.add(new Option("Custom...", "__custom__"));
  if (before === "__custom__") { sel.value = "__custom__"; }
  else if (seen.has(before)) { sel.value = before; }
  else { sel.value = ""; input.value = ""; sel.dataset.custom = "0"; }
  input.style.display = sel.value === "__custom__" ? "" : "none";
}

function onModelChoice(role) {
  const sel = document.getElementById("modelsel_" + role);
  const input = document.getElementById("model_" + role);
  sel.dataset.custom = sel.value === "__custom__" ? "1" : "0";
  input.style.display = sel.value === "__custom__" ? "" : "none";
  if (sel.value === "__custom__") input.focus(); else input.value = "";
  ModelCheck.refresh();
}

// Back to the default. Used whenever a role changes provider: a model id belongs to one provider,
// but "Recent" would keep offering it, and a cloud id would be sent to Ollama.
function resetModel(role) {
  const sel = document.getElementById("modelsel_" + role);
  sel.value = ""; sel.dataset.custom = "0";
  document.getElementById("model_" + role).value = "";
}

function refreshModelSelects() { for (const role of ROLES) fillModelSelect(role); showModelStatus(); ModelCheck.refresh(); }

// Fetch the live catalog for a provider; on failure keep Recent / Custom... usable.
async function loadProviderModels(id, refresh = false) {
  if (!id || id === "ollama" || !providerById(id)) return;
  const entry = liveModels[id] = { ...(liveModels[id] || {}), loading: true, error: "" };
  showModelStatus();
  try {
    const r = await api(`/providers/${encodeURIComponent(id)}/models${refresh ? "?refresh=true" : ""}`);
    const ok = (r.models || []).filter((m) => MODEL_RE.test(m));
    Object.assign(entry, { models: ok, warnings: r.warnings || [], cached: !!r.cached,
                           fetchedAt: r.fetched_at, error: "" });
    if (r.default_model) effectiveModel[id] = r.default_model;
  } catch (e) {
    entry.error = String(e.message || e).slice(0, 160);   // Keeps the last good list, if any.
  }
  entry.loading = false;
  refreshModelSelects();
}
function refreshProviderModels() {
  const ids = new Set(ROLES.map((r) => document.getElementById("backend_" + r).value));
  for (const id of ids) loadProviderModels(id, true);
}
function showModelStatus() {
  const el = document.getElementById("modelStatus");
  if (!el) return;
  const parts = [];
  for (const id of new Set(ROLES.map((r) => (document.getElementById("backend_" + r) || {}).value))) {
    const e = liveModels[id], p = providerById(id);
    if (!e || !p) continue;
    let t = `${p.label}: `;
    if (e.loading) t += "loading models...";
    else if (e.error) t += `live list unavailable (${e.error}); use Recent or Custom...`;
    else t += `${(e.models || []).length} live models${e.cached ? " (cached)" : ""}`;
    if (!e.loading && (e.warnings || []).length) t += ` - ${e.warnings.join("; ")}`;
    parts.push(t);
  }
  el.textContent = parts.join(" | ");
}

// The model a role will send, or "" to omit it (default / empty).
function chosenModel(role) {
  const sel = document.getElementById("modelsel_" + role);
  const raw = sel.value === "__custom__" ? document.getElementById("model_" + role).value.trim() : sel.value;
  const backend = document.getElementById("backend_" + role).value;
  if (!raw || (backend !== "ollama" && raw === defaultModelOf(backend))) return "";
  return raw;
}

async function loadOllamaTags() {
  try {
    const r = await fetch("/ollama/tags").then((x) => x.json());
    ollamaTags = Array.isArray(r.models) ? r.models.filter((m) => MODEL_RE.test(m)) : [];
  } catch (e) { ollamaTags = []; }
  refreshModelSelects();
}

function buildRouteTable() {
  const tbody = document.querySelector("#routeTable tbody");
  const keep = {};
  for (const r of ROLES) {
    const s = document.getElementById("backend_" + r);
    if (s) keep[r] = { backend: s.value, custom: document.getElementById("model_" + r).value,
                       model: document.getElementById("modelsel_" + r).value,
                       isCustom: document.getElementById("modelsel_" + r).dataset.custom === "1" };
  }
  tbody.replaceChildren();
  for (const role of ROLES) {
    const tr = document.createElement("tr");
    tr.appendChild(el("td", role));
    const a = document.createElement("td"), b = document.createElement("td");
    const sel = backendSelect(role);
    if (keep[role]) sel.value = keep[role].backend;
    if (sel.selectedIndex < 0) sel.value = "ollama";
    sel.onchange = () => { resetModel(role); fillModelSelect(role); loadProviderModels(sel.value); ModelCheck.refresh(); };
    const msel = document.createElement("select");
    msel.id = "modelsel_" + role; msel.onchange = () => onModelChoice(role);
    const input = document.createElement("input");
    input.id = "model_" + role; input.placeholder = "model id (e.g. hf.co/org/model)"; input.onchange = () => ModelCheck.refresh();
    a.appendChild(sel); b.append(msel, input, ModelCheck.tag(() => [sel.value, chosenModel(role)]));
    tr.appendChild(a); tr.appendChild(b);
    tbody.appendChild(tr);
    if (keep[role]) {   // Restore, then let fillModelSelect drop it if no longer offered.
      input.value = keep[role].custom;
      msel.dataset.custom = keep[role].isCustom ? "1" : "0";
      fillModelSelect(role);
      if ([...msel.options].some((o) => o.value === keep[role].model)) msel.value = keep[role].model;
      onModelVisibility(role);
    } else { fillModelSelect(role); }
  }
  // Fetch each chosen provider's catalog once; the coordinator caches it for 5 minutes.
  for (const role of ROLES) {
    const id = document.getElementById("backend_" + role).value;
    if (id !== "ollama" && !liveModels[id]) loadProviderModels(id);
  }
  showModelStatus();
  renderFallbacks();   // hierarchy.js
}
function onModelVisibility(role) {
  const sel = document.getElementById("modelsel_" + role);
  document.getElementById("model_" + role).style.display = sel.value === "__custom__" ? "" : "none";
}

// Called on every poll; rebuilds the selects only when a node reports a different model.
function noteNodeModels(nodes) {
  const seen = [...new Set(nodes.map((n) => n.active_model).filter((m) => m && MODEL_RE.test(m)))];
  if (seen.join("|") === nodeModels.join("|")) return;
  nodeModels = seen;
  if (document.getElementById("modelsel_developer")) refreshModelSelects();
}
