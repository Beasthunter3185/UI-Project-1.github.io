// The Folders section of the panel. Changes here are stored at once, apart from the Save button.
(function () {
  const addedText = (r) => `Added. The assistant can see ${r.files}${r.cut ? " or more" : ""} file${r.files === 1 ? "" : "s"} in it.`;
  if (typeof module !== "undefined" && module.exports) { module.exports = { addedText }; return; }

  const $ = (id) => document.getElementById(id), { act } = window.Panel;
  let last = "";
  window.Panel.drawFolders = (list) => {
    if (JSON.stringify(list) === last) return;
    last = JSON.stringify(list);
    $("folders").replaceChildren(...list.map((f) => {
      const line = document.createElement("div"), text = document.createElement("span"), b = document.createElement("button");
      line.className = "item"; text.textContent = `${f.name}: ${f.path}${f.there ? "" : " (not there now)"}`; b.textContent = "Stop reading";
      b.onclick = () => act(b, "/folders/remove", { name: f.name });
      line.append(text, b);
      return line;
    }));
  };
  $("folderPick").onclick = async () => {
    const reply = await act($("folderPick"), "/folders/pick");
    if (reply && reply.folder) { $("folderPath").value = reply.folder; $("folderName").value = reply.name; }
  };
  $("folderAdd").onclick = async () => {
    $("folderNote").textContent = "";
    const reply = await act($("folderAdd"), "/folders/add", { name: $("folderName").value, folder: $("folderPath").value });
    if (reply) { $("folderNote").textContent = addedText(reply); $("folderPath").value = $("folderName").value = ""; }
  };
})();
