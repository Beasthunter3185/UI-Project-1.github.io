// "Needs you" panel and notifications (Alerts tab). Pure helpers first (testable under node), then
// DOM glue. Every server-provided string is set with textContent, never innerHTML: a
// sub-loop goal can come from a model.
(function (root) {
  const PlanCard = typeof module !== "undefined" && module.exports ? require("./plan-card.js") : root.PlanCard;
  const Accept = typeof module !== "undefined" && module.exports ? require("./accept-review.js") : root.AcceptReview;
  const TITLES = { schema_needs_approval: "Approve or reject a plan", reenter_key: "A provider key is missing", retries_exhausted: "Stopped: the retries are used up",
    node_offline_mid_loop: "A PC went away during a task", review_blocked: "Stopped by a reviewer", repo_setup_suggested: "A repo is suggested" };
  const TRIGGER_HELP = {
    schema_needs_approval: "A plan is waiting for your approval before any work starts.",
    reenter_key: "A provider key was lost (keys held in memory are wiped on restart). Enter it again under Settings, Provider keys.",
    retries_exhausted: "Read the last objection below. If one more round can fix it, open the run and press Unblock. If the task was not clear enough, remove the run and start again with a clearer one.",
    node_offline_mid_loop: "The task is queued again and goes on when a PC is ready. Nothing to press, unless that PC should be back: then check it under Nodes.",
    review_blocked: "A reviewer stopped this run. Open the run to read the review. If the reviewer is wrong, accept the work anyway. Unblock only asks the reviewer again. If the reviewer is right, remove the run and start a new one with a clearer task.",
    repo_setup_suggested: "A repository could be bound to this run. Nothing is created unless you do it.",
  };

  const shortId = (id) => (id ? String(id).slice(0, 8) : "");

  // held: the run's plan for a plan item, the run itself for a blocked review.
  function itemModel(item, held, topic) {
    const schemaStatus = item.trigger === "review_blocked" ? null : held;
    const isPlan = item.trigger === "schema_needs_approval";
    const pending = isPlan && schemaStatus && schemaStatus.status === "pending";
    const plan = pending && schemaStatus.schema ? PlanCard.model(schemaStatus) : null;
    return {
      id: item.action_id,
      title: (TITLES[item.trigger] || item.trigger) + (item.run_id ? ": " + (topic || "run " + shortId(item.run_id)) : ""),
      help: TRIGGER_HELP[item.trigger] || "",
      detail: item.detail || "",
      runId: item.run_id,
      canDecide: !!pending,
      // A pending plan is decided with approve/reject; dismissing it is refused by the server.
      canDismiss: !pending,
      review: item.trigger === "review_blocked" ? Accept.reviewOf(held, item.ref) : null,
      plan, subLoops: plan ? plan.parts : [],
    };
  }

  // One line per item (GET /notifications/short): "Closed" once it is closed, with both times.
  function noteText(n) {
    const day = (t) => new Date(t * 1000).toLocaleDateString(), clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const what = (n.closed_at ? "Closed" : "Needs you") + ": " + (TITLES[n.trigger] || n.trigger) + (n.run_id ? " (run " + shortId(n.run_id) + ")" : "");
    if (!n.closed_at || !n.opened_at) return `${day(n.at)} ${clock(n.at)}  ${what}`;
    const end = day(n.opened_at) === day(n.closed_at) ? "" : day(n.closed_at) + " ";
    return `${day(n.opened_at)} ${clock(n.opened_at)} to ${end}${clock(n.closed_at)}  ${what}`;
  }

  // What an older coordinator sends, in the same shape: there every row is its own line.
  const fromRows = (old) => ({ unread: old.unread, older: 0, lines: old.items.map((n) => ({ trigger: n.trigger, run_id: n.run_id, detail: n.detail, at: n.created_at,
    opened_at: n.kind === "action_opened" ? n.created_at : null, closed_at: n.kind === "action_opened" ? null : n.created_at,
    unread: n.read_at ? [] : [n.notification_id] })) });

  function el(doc, tag, text, cls) {
    const node = doc.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function button(doc, label, onclick) {
    const b = el(doc, "button", label);
    b.onclick = onclick;
    return b;
  }

  function renderNeeds(doc, host, models, handlers) {
    host.replaceChildren();
    if (!models.length) { host.appendChild(el(doc, "div", "Nothing needs you.", "muted")); return; }
    for (const m of models) {
      const card = el(doc, "div", null, "card");
      card.appendChild(el(doc, "strong", m.title));
      if (m.help) card.appendChild(el(doc, "div", m.help, "muted"));
      if (m.detail) card.appendChild(el(doc, "div", m.detail));
      if (m.plan) PlanCard.render(doc, card, m.plan);
      const row = el(doc, "div", null, "row");
      if (m.canDecide) {
        row.appendChild(button(doc, "Approve", () => handlers.approve(m)));
        row.appendChild(button(doc, "Reject", () => handlers.reject(m)));
      }
      if (m.review) row.appendChild(button(doc, "Accept anyway", () => handlers.accept(m)));
      if (m.canDismiss) row.appendChild(button(doc, "Dismiss", () => handlers.dismiss(m)));
      if (m.runId) {
        row.appendChild(button(doc, "Open run", () => handlers.openRun(m)));
        row.appendChild(button(doc, "Remove run", () => handlers.removeRun(m)));
      }
      card.appendChild(row);
      host.appendChild(card);
    }
  }

  function renderNotes(doc, host, notes, handlers) {
    host.replaceChildren();
    if (!notes.lines.length) { host.appendChild(el(doc, "div", notes.older ? "No recent notifications." : "No notifications.", "muted")); return; }
    if (notes.unread) host.appendChild(button(doc, `Mark all read (${notes.unread})`, handlers.readAll));
    for (const n of notes.lines) {
      const row = el(doc, "div", null, "row");
      const line = el(doc, "span", noteText(n), n.unread.length ? "" : "muted");
      row.appendChild(line);
      if (n.unread.length) row.appendChild(button(doc, "Read", () => handlers.read(n)));
      if ((notes.blocked || []).includes(n.run_id)) row.appendChild(button(doc, "Remove run", () => handlers.remove(n)));
      host.appendChild(row);
    }
  }

  const api_ = { itemModel, noteText, fromRows, renderNeeds, renderNotes };

  // --- glue (browser only): uses the globals from core.js, runs.js and shell.js ------------
  async function loadNeeds(items) {
    const tab = document.getElementById("t-alerts"), blocked = App.blocked.length,
      label = items.length ? items.length + " open" : blocked ? blocked + " blocked" : "";
    renderIf("alertsTab", label, () => {
      tab.replaceChildren("Alerts");
      if (label) tab.append(document.createElement("br"), label);
    });
    const models = await needModels(items);
    renderIf("needs", models, () => renderNeeds(document, document.getElementById("needs"), models, handlers()));
  }

  // Also used by the Stage map, so both places offer the same cards and buttons.
  async function needModels(items) {
    const models = [];
    for (const item of items) {
      let held = null;
      const end = { schema_needs_approval: "/loop-schema", review_blocked: "" }[item.trigger];
      if (end !== undefined && item.run_id) held = await api("/runs/" + encodeURIComponent(item.run_id) + end).catch(() => null);
      const run = [App.run, ...App.runs, ...App.blocked].find((r) => r && r.run_id === item.run_id);
      models.push(itemModel(item, held, run && run.topic));
    }
    return models;
  }

  function handlers() {
    return {
      // The digest makes the server refuse if the plan is no longer the one on this card.
      approve: (m) => decide(m, "approve", m.plan && m.plan.digest ? { digest: m.plan.digest } : undefined),
      reject: (m) => {
        const note = window.prompt("Why reject this plan? (optional)", "");
        if (note === null) return;
        return decide(m, "reject", { note: note.slice(0, 500) });
      },
      accept: (m) => Accept.ask(m.runId, m.review),
      dismiss: async (m) => {
        await api("/action-items/" + encodeURIComponent(m.id) + "/resolve", { method: "POST" })
          .catch((e) => alert(e.message));
        await refreshAll();
      },
      openRun: (m) => selectRun(m.runId),
      removeRun: (m) => removeById(m.runId),
    };
  }

  async function decide(m, verb, body) {
    try {
      const path = "/runs/" + encodeURIComponent(m.runId) + "/loop-schema/" + verb;
      await (body ? post(path, body) : api(path, { method: "POST" }));
    } catch (err) { alert(err.message); }
    await refreshAll();
  }

  async function loadNotes() {
    const found = await api(`/notifications/short?more=${Lists.wanted("notes")}`).catch(async (err) => {
      if (!/^40[45]/.test(err.message)) throw err;
      return fromRows(await api("/notifications?limit=50"));  // An older coordinator.
    });
    const notes = { ...found, blocked: App.blocked.map((r) => r.run_id), more: Lists.wanted("notes") }, host = document.getElementById("notes");
    renderIf("notes", notes, () => { renderNotes(document, host, notes, {
      read: async (n) => { await Promise.all(n.unread.map((id) => api("/notifications/" + id + "/read", { method: "POST" }))); await loadNotes(); },
      remove: (n) => removeById(n.run_id),
      readAll: async () => { await post("/notifications/read-all", {}); await loadNotes(); },
    }); host.append(...Lists.buttons("notes", notes.older, loadNotes)); });
  }

  if (typeof module !== "undefined" && module.exports) module.exports = api_;
  else Object.assign(root, { Approvals: { ...api_, needModels, handlers }, loadNeeds, loadNotes });
})(typeof window !== "undefined" ? window : globalThis);
