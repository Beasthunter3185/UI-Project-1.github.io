// "Tried on 27 Dec: works, ..." and the Try button next to a cloud model (GET /model-checks).
// A model that was never tried may still be used; the line only says so.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const tokens = (chars) => Math.max(1, Math.round(chars / 4 / 500) / 2) + "k";  // About 4 characters per token.

  // [line, class, text of the button or "" for none]
  function words(check) {
    if (!check) return ["Not tried yet.", "muted", "Try this model"];
    if (check.running) return ["Being tried. This can take a few minutes.", "muted", ""];
    const last = check.unfinished ? ` The last try did not finish: ${check.unfinished}.` : "";
    if (check.status === "untested") return ["Not tried yet." + last, "muted", "Try this model"];
    const day = new Date(check.checked_at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
    if (check.status === "failed") return [`Failed on ${day}: ${check.reason}.${last}`, "err", "Try again"];
    const reads = check.max_chars > 5000 ? `reads up to about ${tokens(check.max_chars)} tokens` : "only short reviews";
    return [`Works, tried on ${day}: ${check.seconds} s per answer, ${reads}${check.reason ? ` (${check.reason})` : ""}.${last}`, "muted", "Try again"];
  }
  const find = (checks, provider, model) => checks.find((c) => c.provider_id === provider && c.model === model) || null;
  const pure = { words, find, tokens };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let checks = [], known = null, timer = null, tags = [];  // known: null until read, false on an older coordinator.

  // A line that follows a choice on the page. pick() returns [provider_id, model or ""].
  function tag(pick) {
    const line = el("div", null, "tried"), text = el("small"), button = el("button"), item = { line, draw };
    let shown = "";
    button.type = "button";
    text.setAttribute("role", "status");
    line.append(text, button);
    function draw() {
      const [provider, chosen] = pick(), cloud = known && provider && provider !== "ollama" && providerById(provider);
      line.hidden = !cloud;
      if (!cloud) return;
      const model = chosen || defaultModelOf(provider), check = find(checks, provider, model), key = JSON.stringify([provider, model, check]);
      if (key === shown) return;
      shown = key;
      const [say, cls, act] = words(check);
      text.textContent = say; text.className = cls;
      button.hidden = !act; button.textContent = act; button.disabled = false;
      button.setAttribute("aria-label", `${act}: ${model}`);
      button.onclick = async () => {
        if (!confirm(`Try ${model}? It answers a few fixed test reviews, usually 3 to 6 requests, and that uses part of the free allowance. None of your code is sent.`)) return;
        button.disabled = true;
        try { await post(`/providers/${encodeURIComponent(provider)}/try`, chosen ? { model: chosen } : {}); await load(); }
        catch (err) { text.textContent = readable(err); text.className = "err"; button.disabled = false; shown = ""; }
      };
    }
    tags.push(item);
    queueMicrotask(refresh);  // The caller first puts the line and its form on the page.
    return line;
  }
  function readable(err) {
    try { const d = JSON.parse(err.message.slice(err.message.indexOf(": ") + 2)).detail; return typeof d === "string" ? d : err.message; } catch (e) { return err.message; }
  }
  function refresh() {
    tags = tags.filter((t) => t.line.isConnected || !t.seen);  // Lists are rebuilt often; forget lines that are gone.
    for (const t of tags) { t.seen = t.seen || t.line.isConnected; t.draw(); }
  }
  async function load() {
    clearTimeout(timer);
    try { checks = await api("/model-checks"); known = true; } catch (err) { if (known === null) known = false; }
    refresh();
    if (checks.some((c) => c.running)) timer = setTimeout(load, 3000);
  }
  root.ModelCheck = { tag, refresh, load, all: () => checks };
  $("provTried").append(tag(() => [$("provSel").value, $("provModel").value.trim()]));
  $("provModel").addEventListener("change", refresh);
})(typeof window !== "undefined" ? window : globalThis);
