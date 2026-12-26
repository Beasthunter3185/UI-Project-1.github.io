// Puts the code of a finished run that has no repo into a folder on this device, or into one .zip.
(function (root) {
  let folder = null, run = null, found = { files: [], refused: [] }, off = new Set(), message = ["", false];
  const draws = [];
  const redraw = () => draws.forEach((draw) => draw());
  const say = (text, bad = false) => { message = [text, bad]; redraw(); };
  const button = (text, action, cls) => { const b = el("button", text, cls); b.type = "button"; b.onclick = action; return b; };

  async function choose() {
    try {
      const dir = await Folders.pick("agent-code", "readwrite");
      if (dir) { folder = dir; await Folders.keep("code", dir); say(""); }
    } catch (err) { say(err.message, true); }
  }

  const wanted = () => found.files.filter((f) => !off.has(f.path));

  async function save() {
    try {
      if (!folder) await choose();
      if (!folder) return;
      if (!(await Folders.allowed(folder))) return say("The browser was not given permission to write to that folder.", true);
      const files = wanted(), changed = [];
      for (const f of files) {
        const now = await Folders.read(folder, f.path);
        if (now !== null && now !== f.text) changed.push(f.path);
      }
      if (changed.length && !confirm(`Replace ${changed.length} file(s) already in ${folder.name}?\n\n${changed.slice(0, 15).join("\n")}`)) return;
      for (const f of files) await Folders.write(folder, f.path, f.text);
      say(`Saved ${files.length} file(s) to ${folder.name}.`);
    } catch (err) {
      say(err.name === "NotFoundError" ? "That folder is gone. Choose it again." : `Not everything was saved: ${err.message}`, true);
    }
  }

  function download() {
    const link = document.createElement("a"), url = URL.createObjectURL(new Blob(CodeFiles.zip(wanted()), { type: "application/zip" }));
    link.href = url; link.download = `${Folders.shortName(run.topic) || "code"}.zip`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function folderLine(box) {
    const line = el("div", null, "row");
    line.append(button(folder ? "Change folder" : "Choose folder", choose), el("span", folder ? folder.name : "No folder chosen", "muted"));
    if (Folders.supported) box.append(line); else box.append(el("p", Folders.WHY_NOT + " A .zip download works everywhere.", "muted"));
  }

  function fileRow(f) {
    const label = el("label", null, "check"), tick = el("input"), notes = [];
    tick.type = "checkbox"; tick.checked = !off.has(f.path);
    tick.onchange = () => { if (tick.checked) off.delete(f.path); else off.add(f.path); redraw(); };
    if (f.guessed) notes.push("the agent gave no file name");
    if (f.replaces) notes.push(`replaces the one from ${f.replaces}`);
    label.append(tick, el("span", f.path), el("small", [`part ${f.part}`, ...notes].join(", "), "muted"));
    return label;
  }

  // In the run's own view, once it is finished.
  function drawRun() {
    const box = $("codeBox");
    box.replaceChildren();
    if (!run || !found.files.length) return;
    box.append(el("h3", "Save the code"));
    if (run.status !== "completed") { box.append(el("p", "Available when every review has passed.", "muted")); return; }
    folderLine(box);
    box.append(...found.files.map(fileRow));
    if (found.refused.length) box.append(el("p", `Left out, because the name is not a safe path: ${found.refused.join(", ")}`, "err"));
    const line = el("div", null, "row"), count = wanted().length, zip = button("Download .zip", download);
    const go = button(folder ? `Save to ${folder.name}` : "Save to a folder", save, "primary");
    go.disabled = zip.disabled = !count;
    if (Folders.supported) line.append(go);
    line.append(zip, el("span", message[0], message[1] ? "err" : "muted"));
    box.append(line, el("p", "Agents wrote these files. Look through them before you run them.", "muted"));
  }

  // In the form for a new run: only the choice.
  function drawForm() {
    const box = $("codeFolder");
    box.replaceChildren(el("span", "Where the finished code goes", "muted"));
    folderLine(box);
    box.append(el("small", "You save it with one click under DAG & Loops when the run is finished.", "muted"));
  }
  draws.push(drawRun, drawForm);

  // Called with the outputs timeline.js already loaded, the developer's newest answer of each part.
  function show(nextRun, entries) {
    const answers = nextRun.repo_id ? [] : entries.filter((e) => e.final && e.task.role === "developer" && e.result)
      .sort((a, b) => a.art.created_at - b.art.created_at).map((e) => ({ part: e.part, text: e.result.response }));
    const next = CodeFiles.collect(answers), key = (r, f) => JSON.stringify([r && r.run_id, f.files]);
    if (key(run, found) !== key(nextRun, next)) {
      // Unnamed snippets next to named files are usually examples, so they start unticked.
      off = new Set(next.files.some((f) => !f.guessed) ? next.files.filter((f) => f.guessed).map((f) => f.path) : []);
      message = ["", false];
    }
    run = nextRun; found = next;
    drawRun();
  }

  Folders.recall("code").then((kept) => { folder = kept || null; redraw(); });
  root.SaveCode = { show };
})(window);
