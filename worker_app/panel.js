// The worker's control panel. The first part is pure (tested under node).
(function () {
  // One line for the top right, and one that says what to do next.
  function summary(s) {
    const c = s.choices, w = s.worker || {}, load = w.load || {};
    if (!c.paired) return ["Not connected", s.code ? "Waiting for your approval in the dashboard." : "Work through steps 1 to 3."];
    if (s.refused) return ["Refused", "The coordinator no longer accepts this PC. Connect again with a new code."];
    if (!c.default_model) return ["No model", "Choose a model in step 2 and save."];
    if (c.paused) return ["Paused", "This PC takes no work until you resume it."];
    if (!s.running || !w.connected) return ["Connecting", "If this takes long, check Tailscale and the log below."];
    if (!w.compute) return ["Ready, compute off", "Turn compute on for this PC in the dashboard, tab Nodes."];
    if (w.busy) return ["Working", ""];
    return load.waiting ? ["Waiting", `No new work now: ${load.waiting}.`] : ["Ready for work", ""];
  }
  const pairingText = { rejected: "The request was rejected in the dashboard.", expired: "The code ran out after 15 minutes. Ask again.", unreachable: "The coordinator does not answer right now. Trying again." };
  // After "Choose folder": what the worker will find there.
  function chosenText(r) {
    const start = r.inside ? "That is a repo itself, so the folder around it is used. " : "";
    return start + (r.repos.length ? `Repos found: ${r.repos.join(", ")}.` : "No git repos in it yet.") + " Press Save to use it.";
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { summary, pairingText, chosenText }; return; }

  const $ = (id) => document.getElementById(id);
  const CHECKS = ["pause_on_battery", "yield_gpu", "allow_checks"], TEXTS = ["hours", "repos_root", "context_tokens"];
  let state = null, filled = false, dirty = false;

  async function send(path, body) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const reply = await res.json();
    if (!res.ok) throw new Error(reply.detail);
    return reply;
  }
  // Runs an action, shows its new state or its error.
  async function act(button, path, body) {
    button.disabled = true; $("error").textContent = "";
    try { const reply = await send(path, body); if (reply.choices) draw(reply); return reply; }
    catch (err) { $("error").textContent = err.message; $("error").scrollIntoView({ block: "center" }); return null; }
    finally { button.disabled = false; if (state) draw(state); }
  }

  window.Panel = { act, drawTools() {}, drawVoice() {}, drawFolders() {}, drawApps() {}, drawProjects() {} };  // tools.js fills in the rest.

  function drawPrograms(s) {
    const rows = [["tailscale", "Tailscale", s.tailscale ? "connected" : "open it and sign in"], ["ollama", "Ollama", s.models ? "running" : "start Ollama"], ["git", "Git (for work on repos)", "installed"]];
    const key = JSON.stringify([rows, s.programs, s.work.running]);
    if (drawPrograms.last === key) return;
    drawPrograms.last = key;
    $("programs").replaceChildren(...rows.map(([id, name, note]) => {
      const line = document.createElement("div"), text = document.createElement("span");
      line.className = "item"; text.textContent = name; line.append(text);
      if (s.programs[id]) { const ok = document.createElement("span"); ok.className = "muted"; ok.textContent = note; line.append(ok); }
      else {
        const b = document.createElement("button");
        b.textContent = `Install ${name.split(" ")[0]}`; b.disabled = s.work.running;
        b.onclick = () => act(b, "/install", { program: id });
        line.append(b);
      }
      return line;
    }));
  }

  function drawModels(s) {
    const names = s.models || [], key = JSON.stringify([names, s.choices.default_model]);
    if (drawModels.last !== key) {
      drawModels.last = key;
      const chosen = dirty ? $("model").value : s.choices.default_model;
      const all = chosen && !names.includes(chosen) ? [chosen, ...names] : names;
      $("model").replaceChildren(new Option(names.length ? "Choose a model" : "No model installed yet", ""), ...all.map((n) => new Option(n, n)));
      $("model").value = chosen;
    }
    $("pull").hidden = !s.models || names.includes(s.suggested.name);
    $("pull").textContent = `Download ${s.suggested.name} (${s.suggested.size}), suggested for this PC`;
    $("pull").disabled = s.work.running;
  }

  function draw(s) {
    state = s;
    const [title, hint] = summary(s), c = s.choices;
    $("name").textContent = c.paired ? c.node_id : "Agent Worker";
    $("state").textContent = title; $("hint").textContent = hint; $("version").textContent = s.version;
    $("pause").hidden = !c.paired; $("pause").textContent = c.paused ? "Resume" : "Pause this PC";
    $("gpu").textContent = `${s.gpu ? `${s.gpu.name}, ${Math.round(s.gpu.vram_mb / 1024)} GB` : "No graphics card found; models run slowly on the processor"}. ${s.hardware.ram_gb} GB memory.`;
    $("work").textContent = s.work.text;
    drawPrograms(s); drawModels(s); window.Panel.drawTools(s.tools); window.Panel.drawVoice(s); window.Panel.drawFolders(s.folders); window.Panel.drawApps(s.apps); window.Panel.drawProjects(s.projects, s.work);
    $("ask").hidden = c.paired || !!s.code; $("code").hidden = !s.code; $("joined").hidden = $("unpair").hidden = !c.paired;
    $("digits").textContent = s.code || "";
    $("joined").textContent = `Connected to ${c.coordinator_url} as ${c.node_id}.`;
    if (pairingText[s.pairing]) $("error").textContent = pairingText[s.pairing];
    $("autostart").checked = s.autostart; $("autostart").disabled = !s.installed;
    if (!filled) {  // Once: later polls must not overwrite what is being typed.
      filled = true;
      $("node").value = c.node_id; $("address").value = c.coordinator_url;
      CHECKS.forEach((id) => { $(id).checked = c[id]; }); TEXTS.forEach((id) => { $(id).value = c[id]; });
    }
  }

  const changed = () => { dirty = true; $("saved").textContent = "Not saved yet."; };
  [...CHECKS, ...TEXTS, "model"].forEach((id) => { $(id).oninput = changed; });
  $("save").onclick = async () => {
    const body = { default_model: $("model").value };
    CHECKS.forEach((id) => { body[id] = $(id).checked; }); TEXTS.forEach((id) => { body[id] = $(id).value.trim(); });
    if (await act($("save"), "/save", body)) { dirty = false; $("saved").textContent = "Saved."; }
  };
  $("choose").onclick = async () => {
    $("chosen").textContent = "Choose the folder in the window that opens.";
    const reply = await act($("choose"), "/choose-folder", { start: $("repos_root").value.trim() });
    $("chosen").textContent = reply && reply.folder ? chosenText(reply) : "";
    if (reply && reply.folder) { $("repos_root").value = reply.folder; changed(); }
  };
  $("autostart").onchange = () => act($("autostart"), "/autostart", { on: $("autostart").checked });
  $("pause").onclick = () => act($("pause"), "/pause", { on: !state.choices.paused });
  $("pull").onclick = () => act($("pull"), "/pull", { model: state.suggested.name });
  $("join").onclick = () => act($("join"), "/ask", { coordinator_url: $("address").value, node_id: $("node").value });
  $("cancel").onclick = () => act($("cancel"), "/cancel");
  $("unpair").onclick = () => { if (confirm("Stop work on this PC and connect it again?")) act($("unpair"), "/unpair"); };
  $("find").onclick = async () => {
    const reply = await act($("find"), "/find");
    if (!reply) return;
    $("found").replaceChildren(...reply.found.map((f) => new Option(f.name, f.url)));
    if (reply.found.length) $("address").value = reply.found[0].url;
    else $("error").textContent = "No coordinator found. Check that Tailscale is connected here and that the coordinator is running, or type its address.";
  };
  $("logs").ontoggle = async () => { if ($("logs").open) $("log").textContent = ((await act($("save"), "/log")) || { lines: [] }).lines.join("\n") || "Empty."; };

  const poll = () => fetch("/state").then((r) => { if (!r.ok) throw new Error(); return r.json(); }).then(draw)
    .catch(() => { $("state").textContent = "Closed"; $("hint").textContent = "Open this window again with Worker.exe."; });
  poll(); setInterval(() => { if (!document.hidden) poll(); }, 2000);
})();
