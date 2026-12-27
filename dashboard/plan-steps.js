// Plan tab: where a plan stands, the one main button for what comes next, and why a button cannot be
// pressed. Worked out from what the page already knows; approving stays in Alerts.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const STEPS = ["Describe", "Parts", "Check", "Approve"];
  const NAME = /^[a-z0-9][a-z0-9_-]{0,39}$/;

  // The first thing that keeps the parts from being saved, or "". The coordinator checks again.
  function saveProblem(plan) {
    if (!plan.parts.length) return "Add a part first.";
    const seen = new Set();
    for (const p of plan.parts) {
      if (!p.id) return "A part has no name yet.";
      if (!NAME.test(p.id)) return `The name "${p.id}" may have only lower case letters, digits, - and _, at most 40.`;
      if (seen.has(p.id)) return `Two parts are called ${p.id}.`;
      seen.add(p.id);
      if (!p.goal.trim()) return `Part ${p.id} has no goal yet.`;
    }
    for (const p of plan.parts) for (const d of p.depends_on) if (!seen.has(d) || d === p.id) return `Part ${p.id} starts after ${d}, which is not another part.`;
    return "";
  }

  // The same for checking the plan as a whole. repos: how many the plan has.
  function checkProblem(plan, repos, accepted) {
    const bad = saveProblem(plan);
    if (bad) return bad;
    const homeless = repos > 1 && plan.parts.find((p) => !p.source), taken = repos && plan.parts.find((p) => p.id === "combined");
    if (homeless) return `Part ${homeless.id} does not say which repo it is for.`;
    if (taken) return "The name combined is used for the step that puts the parts together. Rename that part.";
    const n = plan.open_questions.length;
    if (n && !accepted) return `${n} open ${n === 1 ? "question is" : "questions are"} left. Answer ${n === 1 ? "it" : "them"} in the plan, or tick that you go ahead without.`;
    return "";
  }

  // s: { status, handed, version, dirty, waiting, busy, models, plan, repos, accepted, failed }
  // Returns { step, main: { id, text, why } or null, note }. why: "" when it can be pressed.
  function next(s) {
    const main = (step, id, text, why = "", note = "") => ({ step, main: { id, text, why: s.busy ? "One moment." : why }, note });
    if (s.status === "archived") return { step: null, main: null, note: "This plan is archived. Restore it to go on." };
    if (s.status === "handed_off") {
      if (s.handed === "rejected") return main(3, "edit", "Edit again", "", "You rejected this plan. Nothing was started.");
      if (s.handed === "pending" || s.handed === "mixed") return main(3, "alerts", "Review it in Alerts", "", s.handed === "mixed" ? "Each repo has its own run." : "Nothing starts before you approve it there.");
      return main(3, "run", "Show the run", "", s.handed === "approved" ? "Approved." : "Handed off as a run.");
    }
    if (s.status === "frozen") return main(2, "handoff", "Hand off for approval", "", "Read it as a whole. Handing off starts nothing; you approve it in Alerts.");
    if (s.waiting) return { step: s.version ? 1 : 0, main: null, note: "A model is writing. On a PC this can take a few minutes." };
    if (s.dirty) return main(1, "save", "Save changes", saveProblem(s.plan));
    if (!s.version) {
      const again = s.failed ? "The last try did not work; the chat says why." : "";
      return s.models ? main(0, "write", "Write the plan", "", again || "Say more in a message first if the title is not enough. You can also fill in the parts yourself.")
        : main(0, "save", "Save changes", saveProblem(s.plan) || "Nothing has changed yet.", "No planning model is set, so write the parts yourself.");
    }
    return main(1, "check", "Check the plan", checkProblem(s.plan, s.repos, s.accepted), "Checking stops edits so you can read the plan as a whole. It starts nothing.");
  }

  // Why the buttons under the chat cannot be pressed; "" when they can.
  function chat(s) {
    const all = s.busy ? "One moment." : s.waiting ? "Wait for the answer that is being written." : !s.models ? "No planning model is set." : "";
    const saved = s.dirty ? "Save or discard your changes to the plan first." : "";
    return { send: all, write: all || saved, critique: all || saved || (s.version ? "" : "There is no saved plan to criticise yet.") };
  }

  const pure = { STEPS, saveProblem, checkProblem, next, chat };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const box = el("div"), list = el("ol"), line = el("div", null, "row"), main = el("button", "", "primary"), why = el("span"), chatWhy = el("p", null, "muted"), set = el("button", "Choose planning models");
  const marks = STEPS.map((name) => el("li", name));
  box.id = "planSteps"; main.type = "button"; main.id = "planMain"; why.setAttribute("role", "status"); why.id = "planMainWhy";
  main.setAttribute("aria-describedby", why.id);
  list.append(...marks); line.append(main, why); box.append(list, line);
  $("planInfo").after(box);
  $("planRetry").parentNode.after(chatWhy, set);
  set.onclick = async () => { await PlanChat.open(null); if (!$("planHome").hidden) { $("planModels").open = true; $("planModels").scrollIntoView(); } };
  const text = (node, value) => { if (node.textContent !== value) node.textContent = value; };  // Never touched by a poll that changes nothing.

  function refresh() {
    const s = PlanDraft.facts();
    box.hidden = !s;  // Another plan is being opened.
    if (!s) return;
    const now = next(s), c = chat(s);
    marks.forEach((m, i) => { m.className = i < now.step || now.step === null ? "past" : ""; if (i === now.step) m.setAttribute("aria-current", "step"); else m.removeAttribute("aria-current"); });
    main.hidden = !now.main;
    if (now.main) { text(main, now.main.text); main.disabled = !!now.main.why; main.onclick = () => PlanDraft.run(now.main.id); }
    text(why, (now.main && now.main.why) || now.note); why.className = now.main && now.main.why ? "why" : "muted";
    for (const [id, reason] of [["planSend", c.send], ["planWrite", c.write], ["planCritique", c.critique], ["planRetry", c.send]]) $(id).disabled = !!reason;
    // One line: what stops all of them, else what stops only some.
    text(chatWhy, c.send || (c.write ? "Write and Critique: " + c.write : c.critique ? "Critique: " + c.critique : ""));
    chatWhy.hidden = !chatWhy.textContent || $("planAsk").hidden; set.hidden = s.models || $("planAsk").hidden;
  }
  root.PlanSteps = { ...pure, refresh };
})(typeof window !== "undefined" ? window : globalThis);
