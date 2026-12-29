// Build tab, plans: the editable plan, checking it as a whole and handing it off. Loaded before plan-chat.js.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const Parts = typeof module !== "undefined" && module.exports ? require("./plan-parts.js") : root.PlanParts;
  const { lines, ids, newPart, rename } = Parts;
  const blank = () => ({ summary: "", parts: [], open_questions: [] });
  // A plan nobody has written yet starts with one empty part. It is no version until it is saved.
  const starter = (checks) => ({ ...blank(), parts: [newPart([], checks)] });

  // What an edit is based on, against what the server has now.
  const outdated = (edit, latest) => edit.dirty && edit.base !== latest;

  // Taking an answer writes it into every part, because that is what the agents are told and what you approve.
  const NOTES = 20, NOTE = 300;  // The coordinator's limits (loop_schema.Brief).
  function take(plan, questions) {
    for (const q of questions) {
      const line = `Decided: ${q} ${plan.suggested_answers[q]}`.slice(0, NOTE);
      if (plan.parts.some((p) => p.invariants.length >= NOTES)) return `A part already has ${NOTES} lines under "Must stay true", so "${q}" is still open.`;
      for (const p of plan.parts) p.invariants.push(line);
      plan.open_questions = plan.open_questions.filter((x) => x !== q);
      delete plan.suggested_answers[q];
    }
    return "";
  }

  const pure = { take, lines, ids, blank, starter, newPart, rename, outdated };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let edit = null, session = null, repo = false, waiting = false, warnings = [], handed = null, accept = null, wanted = null;  // repo: has any.
  const path = () => "/schematics/" + encodeURIComponent(session.session_id);
  const { button } = Parts;
  const touched = () => { edit.dirty = true; PlanKeep.save(session.session_id, edit); sync(); };
  const field = (label, value, set, rows, max) => Parts.field(label, value, (v) => { set(v); touched(); }, rows, max);
  const repoIds = () => (session ? session.sources.map((s) => s.repo_id) : []);
  const form = () => ({ edit, session, repo, touched, draw });

  function editor() {
    const box = $("planDraft"), plan = edit.plan, wide = el("div", null, "fields wide");
    wide.append(field("Summary", plan.summary, (v) => { plan.summary = v; }, 2, 2000));
    const last = el("div", null, "fields wide");
    last.append(field("Open questions, one per line. Remove the ones that are settled.", plan.open_questions.join("\n"), (v) => { plan.open_questions = lines(v); }, 2));
    last.append(...suggestions(plan));
    const add = button("Add a part", () => { plan.parts.push(newPart(plan.parts, ModelLists.defaults(repoIds()))); touched(); draw(); });
    add.disabled = plan.parts.length >= Parts.MAX;
    const save = el("div", null, "row"), discard = button("Discard changes", () => { forget(); draw(); });
    discard.id = "draftDiscard";
    save.append(add, discard);
    if (add.disabled) save.append(el("span", `A plan has at most ${Parts.MAX} parts.`, "muted"));
    accept = el("input"); accept.type = "checkbox"; accept.onchange = sync;
    const acceptRow = el("label", null, "check");
    acceptRow.id = "draftAcceptRow"; acceptRow.append(accept, "Go ahead with the open questions unanswered");
    box.append(el("div", "", "err"), wide, ...plan.parts.map((p) => Parts.card(p, form())), ...Parts.undoLine(form()), last, acceptRow, save);
    box.firstChild.id = "draftNote";
    sync();
  }

  function suggestions(plan) {
    const open = plan.open_questions.filter((q) => (plan.suggested_answers || {})[q]);
    if (!open.length || !plan.parts.length) return [];
    const box = el("div", null, "card");
    const doIt = (list) => { const full = take(plan, list); touched(); draw(); if (full) $("planSuggested").querySelector(".err").textContent = full; };
    box.id = "planSuggested";
    box.append(el("b", "Suggested answers"));
    for (const q of open) {
      const line = el("div", null, "row");
      line.append(el("span", `${q} ${plan.suggested_answers[q]}`), button("Take it", () => doIt([q])));
      box.append(line);
    }
    if (open.length > 1) box.append(button("Take all of them", () => doIt(open)));
    box.append(el("small", "Taking an answer adds it to \"Must stay true\" of every part, so the agents are told. You can edit it there.", "muted"), el("p", "", "err"));
    return [box];
  }

  // Buttons and notes only, so typing never redraws the form.
  function sync() {
    if (session.status === "open" && $("draftNote")) {
      const old = outdated(edit, session.latest_version);
      $("draftNote").textContent = old ? `Version ${session.latest_version} was written while you were editing version ${edit.base}. Save to replace it with yours, or discard to see it.`
        : edit.kept ? "These are your unsaved changes from before the page was reloaded." : "";
      $("draftNote").className = old ? "err" : "muted";
      $("draftDiscard").hidden = !edit.dirty;
      $("draftAcceptRow").hidden = !edit.plan.open_questions.length;
    }
    PlanSteps.refresh();
  }

  // What the steps are worked out from (plan-steps.js), or null while no plan is open.
  function facts() {
    if (!session || !edit) return null;
    const last = session.messages[session.messages.length - 1];
    return { status: session.status, handed, version: session.latest_version, dirty: edit.dirty, waiting, busy: PlanChat.busy(),
      models: ModelLists.canPlan(), plan: edit.plan, repos: session.sources.length, accepted: !!accept && accept.checked, failed: !!last && last.status === "failed" };
  }

  const saveEdit = () => PlanChat.act(async () => {
    // On top of the newest version: the note above said so if it is not the one that was edited.
    await post(path() + "/draft", { base_version: session.latest_version, draft: edit.plan }, "PUT");
    forget();
  });
  const check = () => PlanChat.act(async () => {
    warnings = (await post(path() + "/freeze", { version: session.latest_version, accept_open_questions: accept.checked })).warnings || [];
  });
  const handOff = () => PlanChat.act(async () => {
    await post(path() + "/hand-off", wanted());
    refreshAll();
  });
  const reopen = () => PlanChat.act(() => post(path() + "/reopen", {}));
  const showRun = () => { App.pinned = true; App.runId = session.run_id; openTab("dag"); };
  // The main button (plan-steps.js) names one of these.
  const run = (id) => ({ save: saveEdit, write: () => PlanChat.ask("draft"), check, handoff: handOff, alerts: () => openTab("alerts"), edit: reopen, run: showRun })[id]();

  function fixed() {
    const box = $("planDraft"), card = el("div", null, "card"), d = session.draft.draft;
    PlanVersions.render(card, d, repo, session.file_marks, warnings);
    box.append(card);
    if (session.status === "frozen") box.append(handOffForm(), button("Edit again", reopen));
    if (session.status === "handed_off" && session.sources.length > 1) for (const s of session.sources) box.append(el("small", `${s.name}: ${s.run_id ? s.run_status : "no part uses it"}`));
    if (session.status === "handed_off" && handed === "mixed") box.append(button("Show the first run", showRun));
    sync();
  }

  function handOffForm() {
    const box = el("div"), fields = el("div", null, "fields"), number = (label, value, min, max) => {
      const f = el("label", label), input = el("input");
      Object.assign(input, { type: "number", min, max, value });
      f.append(input); fields.append(f);
      return input;
    };
    const retries = number("Retries per run", 2, 0, 10), rounds = repo && number("Most rounds per part (empty: saved default)", "", 1, 11);
    const picker = Choices.picker(() => session.sources);
    wanted = () => ({ ...picker.value(), max_retries: parseInt(retries.value, 10) || 0, ...(repo && rounds.value ? { max_rounds: parseInt(rounds.value, 10) } : {}) });
    box.append(fields, picker.box, el("p", "Handing off creates one run per repo, each waiting in Alerts. They start from the commit whose file names were read.", "muted"));
    return box;
  }

  function draw() {
    const d = session.draft;
    if (!edit) edit = { base: session.latest_version, dirty: false, removed: [], plan: d ? structuredClone(d.draft) : starter(ModelLists.defaults(repoIds())) };
    accept = wanted = null;
    $("planVersion").textContent = d ? `version ${d.version}, ${d.author === "planner" ? "written by a model" : "saved by you"}` : "not written yet";
    $("planDraft").replaceChildren();
    if (session.status === "open") editor(); else if (d) fixed(); else sync();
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
    const changed = JSON.stringify(look(next)) !== before;
    if (edit && !edit.dirty && changed) forget();  // Also when a first repo changes what an empty part starts with.
    if (moved || !edit || (changed && !(edit.dirty && next.status === "open"))) draw(); else sync();
  }

  const forget = () => { if (session) PlanKeep.drop(session.session_id); edit = null; };
  const clean = () => !edit || !edit.dirty;
  function leave() {
    if (!clean() && !confirm("Leave without saving your changes to the plan?")) return false;
    forget(); session = null;
    return true;
  }
  root.PlanDraft = { ...pure, show, forget, clean, leave, facts, run };
})(typeof window !== "undefined" ? window : globalThis);
