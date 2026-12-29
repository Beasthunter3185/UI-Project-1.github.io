// Build tab, plans: the parts of a plan: adding, duplicating, moving, removing with undo, and the form of one.
// Loaded before plan-draft.js.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const MAX = 20;
  const lines = (text) => text.split("\n").map((l) => l.trim()).filter(Boolean);
  const ids = (text) => text.split(/[\s,]+/).filter(Boolean);

  function newPart(parts, checks = []) {
    let n = parts.length + 1;
    while (parts.some((p) => p.id === "part-" + n)) n += 1;
    return { id: "part-" + n, goal: "", files: [], invariants: [], risks: [], checks: [...checks], depends_on: [],
             roles: ["developer", "tester", "contrarian"], role_models: {} };
  }

  // Other parts name this one in depends_on, so they follow a rename or a removal.
  function rename(parts, from, to) {
    for (const p of parts) p.depends_on = p.depends_on.flatMap((d) => (d === from ? (to ? [to] : []) : [d]));
  }

  // A name no part has: "api", "api-2", ... Names have at most 40 characters.
  function freeId(parts, wanted) {
    const base = wanted.replace(/-\d+$/, "") || "part";
    let id = wanted, n = 2;
    while (parts.some((p) => p.id === id)) { const end = "-" + n; id = base.slice(0, 40 - end.length) + end; n += 1; }
    return id;
  }

  // The copy names the same files, and in a repo two parts side by side may not change the same
  // file, so there it starts after its original.
  function duplicate(plan, part, repo) {
    const copy = { ...structuredClone(part), id: freeId(plan.parts, part.id) };
    if (repo) copy.depends_on = [part.id];
    plan.parts.splice(plan.parts.indexOf(part) + 1, 0, copy);
    return copy;
  }

  function move(plan, part, step) {
    const from = plan.parts.indexOf(part), to = from + step;
    if (from < 0 || to < 0 || to >= plan.parts.length) return;
    plan.parts.splice(from, 1); plan.parts.splice(to, 0, part);
  }

  // removed: a stack of what can be put back. Removed parts keep following renames too.
  const everyone = (plan, removed) => [...plan.parts, ...removed.map((r) => r.part)];
  function remove(plan, removed, part) {
    const waiting = everyone(plan, removed).filter((p) => p.depends_on.includes(part.id));
    removed.push({ part, at: plan.parts.indexOf(part), waiting });
    plan.parts.splice(plan.parts.indexOf(part), 1);
    rename(everyone(plan, removed), part.id, null);
  }

  // Puts the last removed part back, and "starts after" where it named that part. Later edits stay.
  function undo(plan, removed) {
    const last = removed.pop();
    if (!last) return null;
    last.part.id = freeId(plan.parts, last.part.id);
    for (const p of last.waiting) p.depends_on.push(last.part.id);
    plan.parts.splice(Math.min(last.at, plan.parts.length), 0, last.part);
    return last.part;
  }

  const pure = { MAX, lines, ids, newPart, rename, freeId, duplicate, move, remove, undo, everyone };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  function button(text, action, cls) {
    const b = el("button", text, cls);
    b.type = "button"; b.onclick = action;
    return b;
  }
  function field(label, value, set, rows, max) {
    const box = el("label", label), input = el(rows ? "textarea" : "input");
    if (rows) input.rows = rows;
    if (max) input.maxLength = max;
    input.value = value;
    input.oninput = () => set(input.value);
    box.append(input);
    return box;
  }
  function check(label, on, set) {
    const box = el("label", null, "check"), input = el("input");
    input.type = "checkbox"; input.checked = on;
    input.onchange = () => set(input.checked);
    box.append(input, label);
    return box;
  }
  const toggle = (list, name, on) => (on ? [...list, name] : list.filter((x) => x !== name));

  // form: { edit, session, repo, touched(), draw() } of plan-draft.js.
  function card(part, form) {
    const { edit, session, repo, touched, draw } = form, plan = edit.plan;
    const set = (name, read = (v) => v) => (v) => { part[name] = read(v); touched(); };
    const change = (work) => () => { work(); touched(); draw(); };
    const box = el("div", null, "card"), fields = el("div", null, "fields");
    let before = part.id;
    const id = field("Name (lower case, no spaces)", part.id, (v) => {
      part.id = v.trim(); rename(everyone(plan, edit.removed), before, part.id); before = part.id; touched();
    });
    id.lastChild.onchange = draw;  // Shows the new name in the parts that wait for it.
    fields.append(id, field("Starts after (part names)", part.depends_on.join(", "), set("depends_on", ids)));
    if (session.sources.length > 1) {
      const line = el("label", "Repo"), select = el("select");
      select.append(new Option("choose one", ""), ...session.sources.map((s) => new Option(s.name, s.name)));
      select.value = part.source || "";
      select.onchange = () => set("source")(select.value || null);
      line.append(select); fields.append(line);
    }
    const wide = el("div", null, "fields wide");
    wide.append(field("Goal", part.goal, set("goal"), 2, 500),
      field(repo ? "Files it may change, one per line. Include new files and tests." : "Files, one per line (advice only)", part.files.join("\n"), set("files", lines), 3),
      field("Must stay true, one per line", part.invariants.join("\n"), set("invariants", lines), 2),
      field("Risks, one per line", part.risks.join("\n"), set("risks", lines), 2));
    const roles = el("div", null, "toggles"), checks = el("div", null, "toggles");
    for (const r of ["tester", "contrarian"]) roles.append(check("Review by " + r, part.roles.includes(r), (on) => {
      set("roles")(["developer", "tester", "contrarian"].filter((x) => (x === r ? on : part.roles.includes(x))));
    }));
    if (repo) for (const c of new Set([...ModelLists.checks(session.sources.filter((s) => !part.source || s.name === part.source).map((s) => s.repo_id)), ...part.checks])) checks.append(check(c, part.checks.includes(c), (on) => set("checks")(toggle(part.checks, c, on))));
    box.append(fields, wide, roles);
    if (repo || part.fixes_bug) roles.append(check("Fixes a bug: a new test must show it first", !!part.fixes_bug, set("fixes_bug")));
    if (repo) box.append(el("small", "Checks to run. If no part picks any, the repo's own checks are used, or else your saved default checks."), checks,
      ...(part.checks.includes("pytest") ? [el("small", "pytest needs Python tests in the repo. Without any it fails, so take the tick away then.")] : []));
    box.append(PlanSources.partFacts(part, session, (role, choices) => {
      const { [role]: _, ...rest } = part.role_models || {};
      part.role_models = choices.length ? { ...rest, [role]: choices } : rest;
      touched(); draw();
    }));
    const tools = el("div", null, "row"), at = plan.parts.indexOf(part);
    const tool = (text, action, off) => { if (off) return; const b = button(text, action); b.setAttribute("aria-label", `${text}: ${part.id}`); tools.append(b); };
    const step = (text, by) => () => {  // The button moves with its part, and so does the focus.
      change(() => move(plan, part, by))();
      [...$("planDraft").querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === `${text}: ${part.id}`)?.focus();
    };
    tool("Up", step("Up", -1), at === 0);
    tool("Down", step("Down", 1), at === plan.parts.length - 1);
    tool("Duplicate", change(() => duplicate(plan, part, repo)), plan.parts.length >= MAX);
    tool("Remove part", change(() => remove(plan, edit.removed, part)));
    box.append(tools);
    return box;
  }

  // "Removed api. [Undo]", or nothing.
  function undoLine(form) {
    const { edit, repo, touched, draw } = form, last = edit.removed[edit.removed.length - 1];
    if (!last) return [];
    const line = el("div", null, "row"), back = button("Undo", () => { undo(edit.plan, edit.removed); touched(); draw(); });
    if (edit.plan.parts.length >= MAX) return [];
    line.append(el("span", `Removed ${last.part.id}.`, "muted"), back);
    return [line];
  }

  root.PlanParts = { ...pure, button, field, card, undoLine };
})(typeof window !== "undefined" ? window : globalThis);
