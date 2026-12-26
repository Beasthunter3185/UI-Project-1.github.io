// Plan tab: the editable plan, freezing it and handing it off. Loaded before plan-chat.js.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const Parts = typeof module !== "undefined" && module.exports ? require("./plan-parts.js") : root.PlanParts;
  const { lines, ids, newPart, rename } = Parts;
  const blank = () => ({ summary: "", parts: [], open_questions: [] });

  // What an edit is based on, against what the server has now.
  const outdated = (edit, latest) => edit.dirty && edit.base !== latest;

  const pure = { lines, ids, blank, newPart, rename, outdated };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let edit = null, session = null, repo = false, waiting = false, warnings = [], handed = null;  // repo: has any.
  const path = () => "/schematics/" + encodeURIComponent(session.session_id);
  const { button } = Parts;
  const touched = () => { edit.dirty = true; PlanKeep.save(session.session_id, edit); sync(); };
  const field = (label, value, set, rows, max) => Parts.field(label, value, (v) => { set(v); touched(); }, rows, max);
  const form = () => ({ edit, session, repo, touched, draw });

  function editor() {
    const box = $("planDraft"), plan = edit.plan, wide = el("div", null, "fields wide");
    wide.append(field("Summary", plan.summary, (v) => { plan.summary = v; }, 2, 2000));
    const last = el("div", null, "fields wide");
    last.append(field("Open questions, one per line. Remove the ones that are settled.", plan.open_questions.join("\n"), (v) => { plan.open_questions = lines(v); }, 2));
    const add = button("Add a part", () => { plan.parts.push(newPart(plan.parts)); touched(); draw(); });
    add.disabled = plan.parts.length >= Parts.MAX;
    const save = el("div", null, "row");
    save.append(add, button("Save changes", saveEdit, "primary"), button("Discard changes", () => { forget(); draw(); }));
    save.children[1].id = "draftSave"; save.children[2].id = "draftDiscard";
    const accept = el("label", null, "check"), tick = el("input");
    tick.type = "checkbox"; tick.id = "draftAccept"; accept.id = "draftAcceptRow";
    accept.append(tick, "Go ahead with the open questions unanswered");
    const freeze = button("Freeze the plan", () => PlanChat.act(async () => {
      warnings = (await post(path() + "/freeze", { version: session.latest_version, accept_open_questions: tick.checked })).warnings || [];
    }));
    freeze.id = "draftFreeze";
    box.append(el("div", "", "err"), wide, ...plan.parts.map((p) => Parts.card(p, form())), ...Parts.undoLine(form()), last, save, accept, freeze,
      el("p", "Freezing stops edits so you can check the plan as a whole. It starts nothing.", "muted"));
    box.firstChild.id = "draftNote";
    sync();
  }

  // Buttons only, so typing never redraws the form.
  function sync() {
    if (!$("draftSave")) return;
    const old = outdated(edit, session.latest_version), open = edit.plan.open_questions.length > 0;
    $("draftNote").textContent = old ? `Version ${session.latest_version} was written while you were editing version ${edit.base}. Save to replace it with yours, or discard to see it.`
      : edit.kept ? "These are your unsaved changes from before the page was reloaded." : "";
    $("draftNote").className = old ? "err" : "muted";
    $("draftSave").disabled = $("draftDiscard").disabled = !edit.dirty;
    $("draftSave").disabled ||= waiting;
    $("draftAcceptRow").hidden = !open;
    $("draftFreeze").disabled = edit.dirty || waiting || !session.latest_version;
  }

  const saveEdit = () => PlanChat.act(async () => {
    // On top of the newest version: the note above said so if it is not the one that was edited.
    await post(path() + "/draft", { base_version: session.latest_version, draft: edit.plan }, "PUT");
    forget();
  });
  function fixed() {
    const box = $("planDraft"), card = el("div", null, "card"), d = session.draft.draft;
    PlanVersions.render(card, d, repo, session.file_marks, warnings);
    const actions = el("div", null, "row");
    box.append(card);
    if (session.status === "frozen") handOffForm(box, actions);
    if (session.status === "handed_off") {
      box.append(el("p", { pending: "Waiting for your approval in Alerts. Nothing has started.", approved: "Approved. See the DAG tab.",
        rejected: "You rejected this plan. You can edit it again.", mixed: "Each repo has its own run." }[handed] || "Handed off as a run."));
      if (session.sources.length > 1) for (const s of session.sources) box.append(el("small", `${s.name}: ${s.run_id ? s.run_status : "no part uses it"}`));
      if (["pending", "mixed"].includes(handed)) actions.append(button("Review it in Alerts", () => openTab("alerts"), "primary"));
      if (handed === "approved") actions.append(button("Show the run", () => { App.pinned = true; App.runId = session.run_id; openTab("dag"); }));
    }
    if (session.status === "frozen" || handed === "rejected") actions.append(button("Edit again", () => PlanChat.act(() => post(path() + "/reopen", {}))));
    box.append(actions);
  }

  function handOffForm(box, actions) {
    const fields = el("div", null, "fields"), number = (label, value, min, max) => {
      const f = el("label", label), input = el("input");
      Object.assign(input, { type: "number", min, max, value });
      f.append(input); fields.append(f);
      return input;
    };
    const retries = number("Retries per run", 2, 0, 10), rounds = repo && number("Most rounds per part (empty: saved default)", "", 1, 11);
    box.append(fields, el("p", "Handing off creates one run per repo, each waiting in Alerts. They start from the commit whose file names were read, and use the model order saved on the Deploy tab, or your PC if none is saved.", "muted"));
    actions.append(button("Hand off for approval", () => PlanChat.act(async () => {
        const body = { max_retries: parseInt(retries.value, 10) || 0 };
        if (repo && rounds.value) body.max_rounds = parseInt(rounds.value, 10);
        await post(path() + "/hand-off", body);
        refreshAll();
      }), "primary"));
  }

  function draw() {
    const d = session.draft;
    if (!edit) edit = { base: session.latest_version, dirty: false, removed: [], plan: d ? structuredClone(d.draft) : blank() };
    $("planVersion").textContent = d ? `version ${d.version}, ${d.author === "planner" ? "written by a model" : "saved by you"}` : "not written yet";
    $("planDraft").replaceChildren();
    if (session.status === "open") editor(); else if (d) fixed();
  }

  // What the drawn form depends on, besides the edit itself.
  const look = (s) => [s.status, s.latest_version, s.handed, s.file_marks, s.sources.map((x) => [x.name, x.run_id, x.run_status])];

  // From plan-chat.js on every poll. A dirty form is never replaced, only told about.
  async function show(next, pending) {
    const moved = !session || session.session_id !== next.session_id;
    if (moved) {  // After a reload the edits of this plan may still be here.
      const kept = next.status === "open" ? PlanKeep.load(next.session_id) : null;
      edit = kept && { ...kept, kept: true }; warnings = []; handed = null;
      if (!kept) PlanKeep.drop(next.session_id);
    }
    const before = JSON.stringify(session && look(session));
    session = next; repo = next.sources.length > 0; waiting = pending;
    if (next.status === "handed_off") {
      const states = new Set(next.sources.filter((s) => s.run_id).map((s) => s.run_status));
      if (!states.size) {  // No repo: ask the run itself.
        const held = await api(`/runs/${encodeURIComponent(next.run_id)}/loop-schema`).catch(() => null);
        if (session !== next) return;
        states.add(held && held.status);
      }
      next.handed = handed = states.size > 1 ? "mixed" : [...states][0];
    } else handed = null;
    if (edit && !edit.dirty && edit.base !== next.latest_version) forget();
    const changed = JSON.stringify(look(next)) !== before;
    if (moved || !edit || (changed && !(edit.dirty && next.status === "open"))) draw(); else sync();
  }

  const forget = () => { if (session) PlanKeep.drop(session.session_id); edit = null; };
  const clean = () => !edit || !edit.dirty;
  function leave() {
    if (!clean() && !confirm("Leave without saving your changes to the plan?")) return false;
    forget(); session = null;
    return true;
  }
  root.PlanDraft = { ...pure, show, forget, clean, leave };
})(typeof window !== "undefined" ? window : globalThis);
