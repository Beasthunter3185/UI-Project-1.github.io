// Build tab, plans: the list of plans and the chat of the open one. plan-draft.js edits the plan itself.
// Asking a model only ever adds text or a new plan version; nothing runs before Alerts.
(function (root) {
  const LOCAL = "ollama";

  // --- pure (tested under node) -------------------------------------------------
  // One readable line from an api() error, whose message is "<status>: <JSON body>".
  function problem(err) {
    const text = String((err && err.message) || err), at = text.indexOf(": ");
    try {
      const detail = JSON.parse(text.slice(at + 2)).detail;
      if (Array.isArray(detail)) return detail.map((d) => {
        const where = (d.loc || []).filter((x) => x !== "body" && x !== "draft").join(" ");
        return (where ? where + ": " : "") + String(d.msg).replace(/^Value error, /, "");
      }).join("; ");
      return detail ? String(detail) : text;
    } catch (e) { return text; }
  }

  // The mode to ask for again when the last turn has no answer, else null.
  function unanswered(messages) {
    const last = messages[messages.length - 1];
    if (!last || last.status === "pending") return null;
    return last.role === "user" ? "chat" : last.status === "failed" ? last.mode : null;
  }

  const DOING = { chat: "Writing a reply", draft: "Writing the plan", critique: "Looking for problems in the plan" };

  // names: provider_id -> label.
  function turn(m, names) {
    const label = (id) => (id === LOCAL ? "your PC" : names[id] || "a removed provider");
    const out = { who: m.role === "user" ? "You" : m.mode === "critique" ? "Critic" : "Planner",
                  text: m.content, folded: false, state: m.status, notes: [] };
    if (m.role === "user") return out;
    const looked = m.looked || [];
    if (m.status === "pending") out.text = (looked.length ? "Looked into the repo. " : "") + DOING[m.mode] + "...";
    if (looked.length) out.notes.push("Looked at: " + looked.join(", "));
    if (m.draft_version) { out.text = "Wrote version " + m.draft_version + " of the plan."; out.folded = true; }
    else if (m.status === "failed" && m.content) out.folded = true;
    if (m.status === "failed") out.text = "No answer: " + (m.reason || "unknown reason");
    if (m.provider_id) out.notes.push("Answered by " + label(m.provider_id) + (m.model ? ", " + m.model : "")
      + (m.output_tokens != null ? ", " + m.output_tokens + " tokens" : ""));
    if (m.dropped_chars && m.status === "done") out.notes.push(
      "The oldest " + m.dropped_chars.toLocaleString("en-US") + " characters of the chat did not fit and were left out.");
    for (const f of m.fallbacks || []) out.notes.push("Skipped " + label(f.provider_id) + (f.model ? ", " + f.model : "") + ": " + f.reason);
    return out;
  }

  const STATUS = { open: "Being planned", frozen: "Checked, not handed off", handed_off: "Handed off", archived: "Archived" };
  // What to press next, for the list of plans.
  const nextOf = (p) => ({ open: p.latest_version ? "Next: open it and check the plan" : "Next: open it and write the plan",
    frozen: "Next: open it and hand it off", handed_off: "Approve it in Alerts if it still waits there" })[p.status] || "";
  const pure = { nextOf, problem, unanswered, turn, STATUS };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let openId = PlanKeep.open(), session = null, repos = [], busy = false;
  const repoOf = (id) => repos.find((r) => r.repo_id === id) || null;
  const names = () => Object.fromEntries(providers.map((p) => [p.provider_id, p.label]));
  const say = (id, text) => { $(id).textContent = text; };

  function drawHome(plans) {
    renderIf("planRepos", repos, () => {
      const select = $("buildRepo"), before = select.value;
      select.replaceChildren(new Option("no repo, text only", ""), ...repos.map((r) => new Option(r.name, r.repo_id)));
      select.value = repoOf(before) ? before : "";
      showPrivacy();
    });
    Build.show(repos);
    renderIf("plans", [plans, repos], () => {
      const shown = plans.filter((p) => p.status !== "archived");
      $("planList").replaceChildren(...shown.map((p) => {
        const pick = el("button", null, "pick"), repo = repoOf(p.repo_id);
        pick.append(row(p.title, `${repo ? repo.name : "no repo"}, ${p.latest_version ? "version " + p.latest_version : "no plan written yet"}`, STATUS[p.status], nextOf(p)));
        pick.onclick = () => openPlan(p.session_id);
        return pick;
      }));
      if (!shown.length) $("planList").append(el("p", "No plans yet.", "muted"));
    });
  }

  function showPrivacy() {
    const repo = repoOf($("buildRepo").value);
    $("planCloudRow").hidden = !repo || repo.allow_cloud_review;  // Nothing to decide otherwise.
    say("planPrivacy", PlanSources.privacy(repo ? [{ ...repo, allow_cloud: $("planCloud").checked }] : []));
  }

  function drawTurn(m) {
    const t = turn(m, names()), card = el("div", null, "turn " + (m.role === "user" ? "mine" : "theirs"));
    card.append(el("b", t.who), el("div", t.text, t.state === "failed" ? "text err" : "text"));
    if (t.folded) {
      const more = el("details");
      more.append(el("summary", "Show the full reply"), el("div", m.content, "text"));
      card.append(more);
    }
    for (const note of t.notes) card.append(el("small", note));
    return card;
  }

  function drawOpen() {
    const s = session = { sources: [], ...session };  // An older coordinator sends none.
    const waiting = s.messages.some((m) => m.status === "pending"), open = s.status === "open";
    renderIf("planHead", [s.title, s.status, s.sources], () => {
      say("planName", s.title);
      say("planInfo", `${STATUS[s.status]}. ${PlanSources.privacy(s.sources)}`);
    });
    renderIf("planChat", [s.session_id, s.messages, names(), open], () => {
      const box = $("planChat");
      box.replaceChildren(...s.messages.map(drawTurn));
      if (!s.messages.length && open) box.append(el("p", "Say what you want built, then send it or ask for a plan right away.", "muted"));
      box.scrollTop = box.scrollHeight;
    });
    const again = unanswered(s.messages);
    $("planAsk").hidden = !open;
    $("planRetry").hidden = !again;
    say("planRetry", again === "draft" ? "Write the plan again" : again === "critique" ? "Critique again" : "Get a reply");
    PlanSources.show(s, repos);
    PlanDraft.show(s, waiting); PlanVersions.show(s); PlanLibrary.show(s);
  }

  // Called by every poll while the tab is open, and after each action.
  async function loadPlan() {
    $("planHome").hidden = !!openId; $("planOpen").hidden = !openId;
    const id = openId;
    await Promise.all([ModelLists.load(), Settings.readKeys()]);  // Also gives the checks a part may ask for. Shows its own errors.
    try {
      if (!id) {
        const [plans, found] = await Promise.all([api("/schematics?limit=200&archived=false"), api("/repos")]);
        repos = found;
        drawHome(plans);
        PlanLibrary.showArchived();
        return;
      }
      const found = await api("/schematics/" + encodeURIComponent(id));
      if (openId !== id) return;  // Another plan was opened meanwhile.
      session = found;
      drawOpen();
    } catch (err) {
      if (id && /^404/.test(err.message)) { openId = null; PlanKeep.setOpen(null); return loadPlan(); }  // Kept from another coordinator.
      say(id ? "planErr" : "buildErr", /^404/.test(err.message) && !id ? "Planning needs the updated coordinator." : problem(err));
    }
  }

  function openPlan(id) {
    if (id !== openId && !PlanDraft.leave()) return;
    openId = id; session = null; PlanKeep.setOpen(id);
    for (const box of ["planErr", "buildErr", "planName", "planInfo"]) say(box, "");
    $("planText").value = "";
    for (const box of ["planChat", "planDraft", "planSources"]) $(box).replaceChildren();
    drawn.planHead = drawn.planChat = drawn.planSources = null;
    $("p-build").scrollTop = 0; PlanSteps.refresh();
    return loadPlan();
  }

  // Runs one request at a time and shows what went wrong next to the buttons.
  async function act(work) {
    if (busy) return;
    busy = true; say("planErr", "");
    if (session) drawOpen();
    try { await work("/schematics/" + encodeURIComponent(openId)); } catch (err) { say("planErr", problem(err)); }
    busy = false; PlanSteps.refresh();  // Also when the refresh below fails.
    await loadPlan();
  }

  // Whatever is typed is sent first, so a plan always takes the newest message into account.
  const ask = (mode, needsText) => act(async (path) => {
    const content = $("planText").value.trim();
    if (!content && needsText) throw new Error("Write a message first.");
    if (content) { await post(path + "/messages", { content }); $("planText").value = ""; }
    await post(path + "/generate", { mode });
  });

  $("buildRepo").onchange = () => { showPrivacy(); Build.show(repos); }; $("planCloud").onchange = showPrivacy;
  async function create(text, repoId, cloud = false) {
    const title = Build.title(text), made = await post("/schematics", { title, repo_id: repoId || null, allow_cloud: cloud });
    await openPlan(made.session_id);
    if (title !== text) $("planText").value = text;  // Too long for a title: it is the first message, ready to send.
  }
  $("planCreate").onclick = async () => {
    const text = $("topic").value.trim(), repo = repoOf($("buildRepo").value);
    say("buildErr", "");
    if (!text) { say("buildErr", "Say what you want built first."); $("topic").focus(); return; }
    try {
      await create(text, repo && repo.repo_id, !!repo && !repo.allow_cloud_review && $("planCloud").checked);
      $("topic").value = ""; $("planCloud").checked = false;
      showPrivacy();
    } catch (err) { say("buildErr", problem(err)); }
  };
  $("planSend").onclick = () => ask("chat", true);
  $("planWrite").onclick = () => ask("draft");
  $("planCritique").onclick = () => ask("critique");
  $("planRetry").onclick = () => ask(unanswered(session.messages) || "chat");
  $("planBack").onclick = () => openPlan(null);
  const close = () => { PlanDraft.forget(); openId = session = null; PlanKeep.setOpen(null); };

  Object.assign(root, { PlanChat: { ...pure, act, ask, busy: () => busy, open: openPlan, create, close }, loadPlan });
})(typeof window !== "undefined" ? window : globalThis);
