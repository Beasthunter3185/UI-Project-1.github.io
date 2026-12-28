// The Apps section of the panel. Changes here are stored at once, apart from the Save button.
(function () {
  const line = (a) => `${a.repo}: ${a.command} (port ${a.port})`;
  if (typeof module !== "undefined" && module.exports) { module.exports = { line }; return; }

  const $ = (id) => document.getElementById(id), { act } = window.Panel;
  let last = "";
  window.Panel.drawApps = (s) => {
    if (JSON.stringify(s) === last) return;
    last = JSON.stringify(s);
    $("appBrowser").textContent = s.browser ? "The browser part is set up." : "The browser part is not set up on this PC yet. docs/assistant.md says how.";
    const chosen = $("appRepo").value;
    $("appRepo").replaceChildren(...s.repos.map((r) => new Option(r, r)));
    if (s.repos.includes(chosen)) $("appRepo").value = chosen;
    $("apps").replaceChildren(...s.apps.map((a) => {
      const item = document.createElement("div"), text = document.createElement("span"), b = document.createElement("button");
      item.className = "item"; text.textContent = line(a); b.textContent = "Remove";
      b.onclick = () => act(b, "/apps/remove", { repo: a.repo });
      item.append(text, b);
      return item;
    }));
  };
  $("appAdd").onclick = async () => {
    $("appNote").textContent = "";
    const reply = await act($("appAdd"), "/apps/add", { repo: $("appRepo").value, command: $("appCommand").value, port: $("appPort").value });
    if (reply) { $("appNote").textContent = "Saved."; $("appCommand").value = $("appPort").value = ""; }
  };
})();
