// Plan tab: the list of plans and the chat of the open one. plan-draft.js edits the plan itself.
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

  // Who may read the chat. The coordinator enforces it (schematic_planner._check_privacy).
  function privacy(repo, allowCloud) {
    if (!repo) return "No repo: any model in your planning list may read this chat, cloud ones included.";
    return repo.allow_cloud_review || allowCloud ? "Cloud models in your planning list may read this chat."
      : "This chat stays on your PC. Cloud models in your planning list are skipped.";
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
    if (m.status === "pending") out.text = DOING[m.mode] + "...";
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

  const STATUS = { open: "Being planned", frozen: "Frozen, not started", handed_off: "Handed off", archived: "Archived" };
  const pure = { problem, privacy, unanswered, turn, STATUS };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let openId = null, session = null, repos = [], busy = false;
  const repoOf = (id) => repos.find((r) => r.repo_id === id) || null;
  const names = () => Object.fromEntries(providers.map((p) => [p.provider_id, p.label]));
  const say = (id, text) => { $(id).textContent = text; };

  function drawHome(plans) {
    renderIf("planRepos", repos, () => {
      const select = $("planRepo"), before = select.value;
      select.replaceChildren(new Option("no repo, text only", ""), ...repos.map((r) => new Option(r.name, r.repo_id)));
      select.value = repoOf(before) ? before : "";
      showPrivacy();
    });
    renderIf("plans", [plans, repos], () => {
      const shown = plans.filter((p) => p.status !== "archived");
      $("planList").replaceChildren(...shown.map((p) => {
        const pick = el("button", null, "pick"), repo = repoOf(p.repo_id);
        pick.append(row(p.title, repo ? repo.name : "no repo", STATUS[p.status],
          p.latest_version ? "version " + p.latest_version : "no plan written yet"));
        pick.onclick = () => openPlan(p.session_id);
        return pick;
      }));
      if (!shown.length) $("planList").append(el("p", "No plans yet.", "muted"));
    });
  }

  function showPrivacy() {
    const repo = repoOf($("planRepo").value);
    $("planCloudRow").hidden = !repo || repo.allow_cloud_review;  // Nothing to decide otherwise.
    say("planPrivacy", privacy(repo, $("planCloud").checked));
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
    const s = session, waiting = s.messages.some((m) => m.status === "pending"), open = s.status === "open";
    renderIf("planHead", [s.title, s.status, s.repo_id, repos], () => {
      const repo = repoOf(s.repo_id);
      say("planName", s.title);
      say("planInfo", `${STATUS[s.status]}. ${repo ? "Repo " + repo.name + ". " : ""}${privacy(repo, s.allow_cloud)}`);
    });
    renderIf("planChat", [s.session_id, s.messages, names()], () => {
      const box = $("planChat");
      box.replaceChildren(...s.messages.map(drawTurn));
      if (!s.messages.length) box.append(el("p", "Say what you want built, then send it or ask for a plan right away.", "muted"));
      box.scrollTop = box.scrollHeight;
    });
    const again = unanswered(s.messages);
    $("planAsk").hidden = !open;
    $("planRetry").hidden = !again;
    say("planRetry", again === "draft" ? "Write the plan again" : again === "critique" ? "Critique again" : "Get a reply");
    for (const id of ["planSend", "planWrite", "planCritique", "planRetry"]) $(id).disabled = busy || waiting;
    $("planCritique").disabled = busy || waiting || !s.latest_version;
    PlanDraft.show(s, repoOf(s.repo_id), waiting);
  }

  // Called by every poll while the tab is open, and after each action.
  async function loadPlan() {
    $("planHome").hidden = !!openId; $("planOpen").hidden = !openId;
    const id = openId;
    try {
      if (!id) {
        const [plans, found] = await Promise.all([api("/schematics?limit=50"), api("/repos")]);
        repos = found;
        drawHome(plans);
        PlanModels.load();
        return;
      }
      const found = await api("/schematics/" + encodeURIComponent(id));
      if (openId !== id) return;  // Another plan was opened meanwhile.
      session = found;
      drawOpen();
    } catch (err) {
      say(id ? "planErr" : "planHomeErr", /^404/.test(err.message) && !id ? "Planning needs the updated coordinator." : problem(err));
    }
  }

  function openPlan(id) {
    if (id !== openId && !PlanDraft.leave()) return;
    openId = id; session = null;
    for (const box of ["planErr", "planHomeErr", "planName", "planInfo"]) say(box, "");
    $("planText").value = "";
    $("planChat").replaceChildren(); $("planDraft").replaceChildren();
    drawn.planHead = drawn.planChat = null;
    $("p-plan").scrollTop = 0;
    return loadPlan();
  }

  // Runs one request at a time and shows what went wrong next to the buttons.
  async function act(work) {
    if (busy) return;
    busy = true; say("planErr", "");
    if (session) drawOpen();
    try { await work("/schematics/" + encodeURIComponent(openId)); } catch (err) { say("planErr", problem(err)); }
    busy = false;
    await loadPlan();
  }

  // Whatever is typed is sent first, so a plan always takes the newest message into account.
  const ask = (mode, needsText) => act(async (path) => {
    const content = $("planText").value.trim();
    if (!content && needsText) throw new Error("Write a message first.");
    if (mode !== "chat" && !PlanDraft.clean()) throw new Error("Save your changes to the plan first.");
    if (content) { await post(path + "/messages", { content }); $("planText").value = ""; }
    await post(path + "/generate", { mode });
  });

  $("planRepo").onchange = $("planCloud").onchange = showPrivacy;
  $("planCreate").onclick = async () => {
    const title = $("planTitle").value.trim(), repo = repoOf($("planRepo").value);
    say("planHomeErr", "");
    if (!title) { say("planHomeErr", "Give the plan a title first."); $("planTitle").focus(); return; }
    try {
      const made = await post("/schematics", { title, repo_id: repo ? repo.repo_id : null,
        allow_cloud: !!repo && !repo.allow_cloud_review && $("planCloud").checked });
      $("planTitle").value = ""; $("planCloud").checked = false;
      showPrivacy();
      await openPlan(made.session_id);
    } catch (err) { say("planHomeErr", problem(err)); }
  };
  $("planSend").onclick = () => ask("chat", true);
  $("planWrite").onclick = () => ask("draft");
  $("planCritique").onclick = () => ask("critique");
  $("planRetry").onclick = () => ask(unanswered(session.messages) || "chat");
  $("planBack").onclick = () => openPlan(null);
  $("planArchive").onclick = () => {
    if (!confirm("Archive this plan? It leaves the list and cannot be edited again. A run it started is not affected.")) return;
    act(async (path) => { await post(path + "/archive", {}); PlanDraft.forget(); openId = null; });
  };

  Object.assign(root, { PlanChat: { ...pure, act }, loadPlan });
})(typeof window !== "undefined" ? window : globalThis);
