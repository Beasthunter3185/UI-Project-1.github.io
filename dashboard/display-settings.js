// Settings tab: how much the lists show (app_config.Display). Display only; nothing is ever deleted.
(function (root) {
  const FIELDS = [["run_count", "Finished runs", 1, 200], ["run_days", "Finished runs, days back", 1, 365],
    ["note_count", "Read notifications", 5, 200], ["note_days", "Read notifications, days back", 1, 365],
    ["job_count", "Publish requests", 1, 100], ["node_days", "Fold PCs not seen for, days", 1, 365],
    ["stage_hours", "PCs on the Stage seen in the last, hours", 1, 720], ["stale_days", "Mark a run without activity after, days", 1, 365]];

  // Text from the form to a settings change; throws the sentence to show.
  function read(values) {
    const out = {};
    for (const [name, label, low, high] of FIELDS) {
      const text = String(values[name]).trim(), n = Number(text);
      if (!text || !Number.isInteger(n) || n < low || n > high) throw new Error(`${label}: a whole number from ${low} to ${high}.`);
      out[name] = n;
    }
    return out;
  }
  const pure = { FIELDS, read };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  const box = el("details"), form = el("div", null, "fields"), inputs = {}, msg = el("span", null, "muted");
  const save = el("button", "Save"), reset = el("button", "Back to the defaults"), tools = el("div", null, "row");
  let defaults = null;
  msg.setAttribute("role", "status");
  for (const [name, label, low, high] of FIELDS) {
    const line = el("label", label + " "), input = inputs[name] = el("input");
    Object.assign(input, { type: "number", min: low, max: high });
    line.append(input); form.append(line);
  }
  tools.append(save, reset, msg);
  box.append(el("summary", "Lists"), el("p", "How much the lists show at first, on all your devices. Anything that needs you is always shown, and nothing is deleted.", "muted"), form, tools);
  $("tools").after(box);
  const fill = (values) => { for (const [name] of FIELDS) inputs[name].value = values[name]; };
  const say = (text, bad) => { msg.textContent = text; msg.className = bad ? "err" : "muted"; };

  // Read once on opening: a poll never writes over what is being typed.
  box.ontoggle = async () => {
    if (!box.open) return;
    say("");
    try {
      const view = await api("/config");
      defaults = view.facts.display_defaults || null;
      save.disabled = reset.disabled = !defaults;
      if (defaults) fill(view.settings.display); else say("This needs the updated coordinator.", true);
    } catch (err) { say(err.message, true); }
  };
  async function send(values, done) {
    save.disabled = reset.disabled = true;
    try { fill((await post("/config", { display: read(values) }, "PATCH")).settings.display); say(done); } catch (err) { say(err.message, true); }
    save.disabled = reset.disabled = false;
    await refreshAll();
  }
  save.onclick = () => send(Object.fromEntries(FIELDS.map(([name]) => [name, inputs[name].value])), "Saved.");
  reset.onclick = () => send(defaults, "The defaults are back.");
})(typeof window !== "undefined" ? window : globalThis);
