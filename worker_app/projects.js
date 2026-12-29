// The Projects section of the panel. Changes here are stored at once, apart from the Save button.
(function () {
  const WORDS = { passed: "passes", failed: "fails", timeout: "takes too long", error: "cannot run" };
  // [headline, one line per check]
  function lines(p) {
    const state = !p.there ? "the repo is not in the repos folder any more" : p.ready ? "installed" : "not installed";
    return [`${p.repo}: ${p.where === "apart" ? "separate Linux box" : "my Windows account"}, ${state}`,
      Object.entries(p.checks).map(([name, c]) => {
        const t = p.tried[name];
        return `${name}: ${c.command}` + (t ? ` (${WORDS[t.status]}, ${t.seconds} s)` : "");
      }).concat(p.one ? [`one test file: ${p.one}` + (p.tried["one test file"] ? ` (${WORDS[p.tried["one test file"].status]}, ${p.tried["one test file"].seconds} s)` : "")] : [])];
  }
  // What "Suggest commands" puts in the fields.
  function fields(f) {
    return { install: f.install.join("\n"), checks: Object.entries(f.checks).map(([n, c]) => `${n} = ${c}`).join("\n"), keep: f.keep.join(" "), one: f.one || "",
      note: [...f.notes, ...(f.pipeline.length ? ["The project's own pipeline on GitHub runs: " + f.pipeline.join("; ") + "."] : []), "Read the commands before you save them."].join(" ") };
  }
  function form(p) {
    return { install: p.install.join("\n"), checks: Object.entries(p.checks).map(([n, c]) => `${c.tests ? "" : "*"}${n} = ${c.command}`).join("\n"),
      keep: p.keep.join(" "), one: p.one || "", minutes: Math.max(...Object.values(p.checks).map((c) => c.minutes)) };
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { lines, fields, form }; return; }

  const $ = (id) => document.getElementById(id), { act } = window.Panel;
  let last = "";
  const put = (v) => { $("projectInstall").value = v.install; $("projectChecks").value = v.checks; $("projectKeep").value = v.keep; $("projectOne").value = v.one; if (v.minutes) $("projectMinutes").value = v.minutes; };
  function button(text, action) { const b = document.createElement("button"); b.textContent = text; b.onclick = () => action(b); return b; }

  window.Panel.drawProjects = (s, work) => {
    $("projectNote").textContent = work.text;
    $("projectSave").disabled = $("boxSetup").disabled = work.running;
    const key = JSON.stringify([s, work.running]);
    if (key === last) return;
    last = key;
    $("boxState").textContent = s.box === "ready" ? "The separate Linux box is ready." : s.box ? `The separate Linux box: ${s.box}.`
      : "The separate Linux box keeps strangers' code away from your files. It needs WSL and about 5 GB, once.";
    $("boxSetup").hidden = s.box === "ready";
    const chosen = $("projectRepo").value;
    $("projectRepo").replaceChildren(...s.repos.map((r) => new Option(r, r)));
    if (s.repos.includes(chosen)) $("projectRepo").value = chosen;
    $("projects").replaceChildren(...s.projects.map((p) => {
      const item = document.createElement("div"), [head, checks] = lines(p), title = document.createElement("strong"), row = document.createElement("div");
      title.textContent = head; item.append(title);
      for (const [i, text] of checks.entries()) {
        const line = document.createElement("div"), t = p.tried[Object.keys(p.checks)[i] || "one test file"];
        line.textContent = text; item.append(line);
        if (t && t.status !== "passed") {
          const more = document.createElement("details"), name = document.createElement("summary"), pre = document.createElement("pre");
          name.textContent = "What it said"; pre.textContent = t.output; more.append(name, pre); item.append(more);
        }
      }
      row.className = "row";
      row.append(button("Install and try again", (b) => act(b, "/projects/install", { repo: p.repo })),
        button("Change", () => { $("projectRepo").value = p.repo; $("projectWhere").value = p.where; put(form(p)); $("projectInstall").focus(); }),
        button("Remove", (b) => act(b, "/projects/remove", { repo: p.repo })));
      for (const b of row.children) b.disabled = work.running;
      item.append(row);
      return item;
    }));
  };
  $("projectLook").onclick = async () => {
    const reply = await act($("projectLook"), "/projects/look", { repo: $("projectRepo").value, where: $("projectWhere").value });
    if (reply) { const f = fields(reply.found); put(f); $("projectFound").textContent = f.note; }
  };
  $("projectSave").onclick = () => act($("projectSave"), "/projects/add", { repo: $("projectRepo").value, where: $("projectWhere").value,
    install: $("projectInstall").value, checks: $("projectChecks").value, keep: $("projectKeep").value, one: $("projectOne").value, minutes: $("projectMinutes").value });
  $("boxSetup").onclick = () => act($("boxSetup"), "/projects/box", {});
})();
