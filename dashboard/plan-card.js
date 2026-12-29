// The plan on an approval card: what will run, where, with which models and checks. Everything
// here can come from a model, so it is only ever set with textContent.
(function (root) {
  // held: the reply of GET /runs/{id}/loop-schema. An older coordinator sends only the schema.
  function model(held) {
    const known = held.digest !== undefined && held.digest !== null, repo = held.repo || null;
    const parts = (held.schema.sub_loops || []).map((s) => {
      const brief = s.brief || {}, files = brief.files || [], models = (held.models || {})[s.sub_loop_id] || {};
      const lines = [];
      if (repo) lines.push(files.length ? "May change only: " + files.join(", ") : "May change any file");
      else if (files.length) lines.push("Suggested files: " + files.join(", "));
      if (s.fixes_bug) {
        const readers = (held.proofs || {})[s.sub_loop_id];
        lines.push("Fixes a bug, in two steps. First a new test is written that must fail on the code as it is; it may add new test files" + (files.length ? ", also ones the list above does not name" : "") + ", and nothing else.");
        lines.push("A tester" + (readers ? " (" + readers.join(", then ") + ")" : "") + " says whether it shows this bug. Only then is the bug fixed, and that test may not be changed.");
      }
      for (const role of s.roles || []) if (models[role]) lines.push(role + " uses " + ((held.take_turns || []).includes(role) && models[role].length > 1 ? models[role].join(" or ") + ", in turns" : models[role].join(", then ")));
      if (((held.new_files || {})[s.sub_loop_id] || []).length) lines.push("New files, not in the repo now: " + held.new_files[s.sub_loop_id].join(", "));
      if ((brief.invariants || []).length) lines.push("Must stay true: " + brief.invariants.join("; "));
      if ((brief.risks || []).length) lines.push("Risks: " + brief.risks.join("; "));
      return { id: s.sub_loop_id, goal: s.goal, roles: (s.roles || []).join(", "),
               after: (s.depends_on || []).join(", "), lines };
    });
    if (held.combine) parts.push({ id: "combined", goal: "put all parts together in one branch and run the checks on the whole", after: "all parts",
      roles: held.combine === "nobody" ? "no reviewer" : held.combine + " reads it", lines: ["Git merges the parts on your PC. The developer model steps in only if they clash or a check fails.", "Only this branch is offered for publishing."] });
    const about = [];
    if (repo) {
      about.push("Repo " + repo.name + ", starting from " + (/^[0-9a-f]{40,}$/.test(repo.base_ref) ? "commit " + repo.base_ref.slice(0, 10) : repo.base_ref));
      about.push("Checks: " + repo.checks.map((c) => c.name + (c.required ? "" : " (optional)")).join(", ")
        + ". They run code a model wrote, on your PC.");
      if ((repo.tools || []).length) about.push("Tools: " + repo.tools.map((t) => t.name + (t.sends_out ? " (questions go to " + (t.where || "an unknown place") + ")" : "")).join(", ") + ".");
      if (repo.allow_test_edits) about.push("Existing tests and check settings may be changed.");
    } else if (known) about.push("No repo: the agents write text only and run no checks.");
    else about.push("This coordinator does not report the repo, checks and models. Open the run to see them.");
    return { digest: held.digest || null, about, parts, warnings: held.warnings || [] };
  }

  function render(doc, card, plan) {
    const add = (parent, tag, text, cls) => {
      const node = doc.createElement(tag);
      if (text != null) node.textContent = text;
      if (cls) node.className = cls;
      parent.appendChild(node);
      return node;
    };
    for (const line of plan.about) add(card, "div", line);
    for (const line of plan.warnings) add(card, "div", "Warning: " + line, "err");
    const list = add(card, "ul");
    for (const p of plan.parts) {
      const item = add(list, "li");
      add(item, "div", p.id + ": " + p.goal + "  [" + p.roles + "]" + (p.after ? "  after " + p.after : ""));
      for (const line of p.lines) add(item, "div", line, "muted");
    }
  }

  const PlanCard = { model, render };
  if (typeof module !== "undefined" && module.exports) module.exports = PlanCard; else root.PlanCard = PlanCard;
})(typeof window !== "undefined" ? window : globalThis);
