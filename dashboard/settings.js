// Settings tab: what stands on the closed line of each section, so most need not be opened.
(function (root) {
  const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  // --- pure (tested under node) -------------------------------------------------
  function keys(providers, configs) {
    const on = providers.filter((p) => p.enabled), known = on.filter((p) => configs[p.provider_id]), ready = known.filter((p) => configs[p.provider_id].configured).length;
    if (!on.length) return providers.length ? "none enabled" : "none";
    return [`${ready} ready`, known.length > ready ? `${known.length - ready} without a key` : "", known.length < on.length ? `${on.length - known.length} not checked` : ""].filter(Boolean).join(", ");
  }
  function models(lists) {
    const set = ["developer", "tester", "contrarian", "planner"].filter((r) => (lists[r] || []).length);
    const cloud = set.filter((r) => lists[r].some((c) => c.provider_id !== "ollama"));
    return !set.length ? "none saved: your PC does everything" : `saved for ${set.join(", ")}` + (cloud.length ? `; cloud models for ${cloud.join(", ")}` : "; all on your PC");
  }
  const github = (view, repos) => [count(repos.length, "repo", "repos"), !view.configured ? "publishing is off" : view.online ? "publisher is running" : "publisher is not running",
    (view.ready || []).length ? `${view.ready.length} ready to publish` : ""].filter(Boolean).join(", ");
  function tools(list, repos) {
    const on = new Set(repos.flatMap((r) => r.tools || []));
    return !list.length && !on.size ? "none installed" : `${list.length} installed, ${on.size} switched on`;
  }
  const pure = { keys, models, github, tools };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const configs = {};
  let asked = "";
  const put = (id, text) => { const node = $(id); if (node && node.textContent !== text) node.textContent = text; };

  // One small request per provider, so only when the list of providers changed.
  async function readKeys() {
    const now = JSON.stringify(providers.map((p) => [p.provider_id, p.enabled, p.updated_at]));
    if (now !== asked) {
      asked = now;
      await Promise.all(providers.filter((p) => p.enabled).map(async (p) => { configs[p.provider_id] = await api(`/providers/${encodeURIComponent(p.provider_id)}/config`).catch(() => null); }));
    }
  }

  async function load() {
    await ModelLists.load();
    put("modelsState", models(ModelLists.saved()));
    await readKeys();
    put("keysState", keys(providers, configs));
    const [view, repos, list] = await Promise.all([api("/publish?short=true").catch(() => null), api("/repos").catch(() => null), api("/tools").catch(() => null)]);
    if (view && repos) put("githubState", github(view, repos));
    if (list && repos) put("toolsState", tools(list, repos));
  }
  // The key form changed something: ask again on the next poll.
  const stale = () => { asked = ""; };
  const keyless = () => Object.keys(configs).filter((id) => configs[id] && !configs[id].configured);
  root.Settings = { load, readKeys, keyless, stale };
})(typeof window !== "undefined" ? window : globalThis);
