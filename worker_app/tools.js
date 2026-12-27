// The Tools section of the panel. Changes here are stored at once, apart from the Save button.
(function () {
  const about = (t) => `${t.sends_out ? `Questions go to ${t.where}` : "Runs on this PC"}${t.key ? ", with your key" : ""}. Can use: ${t.functions.join(", ")}.`;
  const lookText = (found) => (found.some((f) => f.read_only) ? "Tick what the agents may use. Things that can change something are greyed out."
    : "Nothing here is marked as read-only by its maker, so it cannot be added yet.");
  if (typeof module !== "undefined" && module.exports) { module.exports = { about, lookText }; return; }

  const $ = (id) => document.getElementById(id), { act } = window.Panel;
  const make = (tag, text, cls) => { const n = document.createElement(tag); if (text) n.textContent = text; if (cls) n.className = cls; return n; };
  let last = "";

  window.Panel.drawTools = (list) => {
    $("docs").hidden = list.some((t) => t.id === "docs");
    if (JSON.stringify(list) === last) return;
    last = JSON.stringify(list);
    $("tools").replaceChildren(...list.map((t) => {
      const line = make("div", "", "item"), text = make("div"), b = make("button", "Remove");
      text.append(make("div", t.name), make("div", about(t), "muted"));
      b.onclick = () => { if (confirm(`Remove ${t.name} and its key from this PC?`)) act(b, "/tools/remove", { id: t.id }); };
      line.append(text, b);
      return line;
    }));
  };

  const busy = async (button, note, path, body) => {
    $("toolNote").textContent = note;
    const reply = await act(button, path, body);
    $("toolNote").textContent = "";
    return reply;
  };
  $("docsAdd").onclick = async () => {
    if (await busy($("docsAdd"), "Asking the documentation service.", "/tools/docs", { key: $("docsKey").value })) { $("docsKey").value = ""; $("toolNote").textContent = "Added. Now switch it on in the dashboard, tab Settings, under Tools."; }
  };
  $("toolLook").onclick = async () => {
    $("toolFound").hidden = true;
    const reply = await busy($("toolLook"), "Asking the tool what it can do. A program can take a minute the first time.", "/tools/look",
      { name: $("toolName").value, target: $("toolTarget").value, key: $("toolKey").value, key_name: $("toolKeyName").value });
    if (!reply) return;
    $("toolFound").hidden = false; $("toolNote").textContent = lookText(reply.functions);
    $("toolList").replaceChildren(...reply.functions.map((f) => {
      const line = make("label", "", "check"), tick = make("input"), text = make("span", f.name + (f.description ? ": " + f.description.slice(0, 160) : ""));
      tick.type = "checkbox"; tick.value = f.name; tick.disabled = !f.read_only;
      if (!f.read_only) text.className = "muted";
      line.append(tick, text);
      return line;
    }));
  };
  $("toolAdd").onclick = async () => {
    const functions = [...document.querySelectorAll("#toolList input:checked")].map((i) => i.value);
    if (!await busy($("toolAdd"), "", "/tools/add", { functions })) return;
    $("toolFound").hidden = true; ["toolName", "toolTarget", "toolKey", "toolKeyName"].forEach((id) => { $(id).value = ""; });
    $("toolNote").textContent = "Added. Now switch it on in the dashboard, tab Settings, under Tools.";
  };
})();
