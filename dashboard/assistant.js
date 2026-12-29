// Ask tab: a chat with the assistant. It looks things up by itself; everything else is a card with a
// button, and the button calls the same routes and questions as the rest of this page.
(function (root) {
  const LOCAL = "ollama";
  const NAMES = { list_runs: "the runs", show_run: "one run", why_stopped: "why a run stopped", needs_you: "what needs you", pcs: "the PCs",
    limits: "the providers' limits", model_tests: "the model tests", list_plans: "the plans", help: "how this works",
    list_repos: "your repos and folders", list_folder: "a folder", read_file: "a file", search: "a search", write_file: "write a file", change_file: "change a file", delete_file: "delete a file", rename_file: "rename a file", run_check: "run a check", try_app: "start the app and look at it", advice: "advice", "?": "a command it wrote wrong" };

  const DOES = new Set(["write_file", "change_file", "delete_file", "rename_file", "run_check", "try_app"]);

  // --- pure (tested under node) -------------------------------------------------
  const detail = (f) => (f.run ? ` (${f.run.slice(0, 8)})` : f.place ? ` (${[f.place, f.text ? `"${f.text}"` : f.check || f.path].filter(Boolean).join(", ")})` : "");
  // One message as the page shows it. names: provider_id -> label.
  function turn(m, names) {
    const label = (id) => (id === LOCAL ? "your PC" : names[id] || "a removed provider");
    const out = { mine: m.role === "user", text: m.content, state: m.status, card: m.card || null, notes: [],
      todo: m.todo || [], step: m.status === "pending" && m.step ? `Step ${m.step} of at most 25. Stop ends it.` : "",
      looks: (m.lookups || []).map((l) => ({ title: `${DOES.has(l.command) ? "Asked to" : "Looked up"} ${NAMES[l.command] || l.command}${detail(l.fields)}`, text: l.text })) };
    for (const [i, l] of (m.lookups || []).entries()) if (l.command === "advice") out.looks[i].title = l.fields.why === "stuck" ? `Got help from ${l.fields.by}` : `Planned by ${l.fields.by}`;
    if (out.mine) return out;
    if (m.status === "pending") out.text = m.waiting;
    if (m.status === "failed") out.text = "No answer: " + (m.reason || "unknown reason");
    if (m.provider_id) out.notes.push(`Answered by ${m.node_id || label(m.provider_id)}${m.model ? ", " + m.model : ""}`);
    for (const f of m.fallbacks || []) out.notes.push(`Skipped ${label(f.provider_id)}${f.model ? ", " + f.model : ""}: ${f.reason}`);
    out.notes.push(...(m.notes || []));
    return out;
  }
  const waits = (chat) => !!chat && chat.messages.some((m) => m.status === "pending");
  const pure = { turn, waits };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const START = ["What needs me?", "What repositories do I have?", "Why did my last run stop?", "Are my PCs ready?"];
  let openId = null, chat = null, ideas = [], busy = false, timer = null;
  const path = (...rest) => ["/assistant/chats", ...rest.map(encodeURIComponent)].join("/");
  const say = (text) => { $("askErr").textContent = text; };

  // Each returns false if the operator changed their mind.
  const ACTIONS = {
    draft_plan: async (f) => { openTab("build"); await PlanChat.create(f.text, f.repo_id); },
    copy_plan: async (f) => { const made = await post(`/schematics/${encodeURIComponent(f.session_id)}/copy`, {}); openTab("build"); await PlanChat.open(made.session_id); },
    fill_run: (f) => Build.fill(f.text, f.repo_id),
    start_run: async (f) => await Build.fill(f.text, f.repo_id) !== false && Build.start(),
    stop_pc_work: () => stopWork(),
    unblock: async (f) => { await post(`/runs/${encodeURIComponent(f.run_id)}/unblock`, { note: f.note, add_retries: f.add_retries }); await refreshAll(); },
    remove_run: (f) => removeById(f.run_id),
    fix_run: async (f) => selectRun((await Closing.start(f.run_id, f.text)).run_id),
  };

  async function press(m, button) {
    button.disabled = true; say("");
    const id = openId;
    try {
      if (await ACTIONS[m.card.command](m.card.fields) !== false) await post(path(id, "cards", m.message_id, "pressed"), {});
    } catch (err) { say(PlanChat.problem(err)); }
    button.disabled = false;
    await loadAsk();
  }

  // done: what else to do once it was pressed.
  function drawCard(m, done) {
    const c = m.card, box = el("div", null, "card"), button = el("button", c.button, "primary");
    box.append(el("strong", c.title));
    if (c.text) box.append(el("div", "The text it would use:", "muted"), el("div", c.text, "text quote"));
    box.append(...c.lines.map((line) => el("div", line)));
    button.disabled = !!c.off; button.onclick = async () => { await press(m, button); if (done) done(); };
    const line = el("div", null, "row");
    if (c.button) line.append(button);
    if (c.off) line.append(el("span", c.off, "muted"));
    box.append(line);
    return box;
  }

  function drawTurn(m, names) {
    const t = turn(m, names), box = el("div", null, "turn " + (t.mine ? "mine" : "theirs"));
    box.append(el("b", t.mine ? "You" : "Assistant"));
    if (t.text) box.append(el("div", t.text, t.state === "failed" ? "text err" : "text"));
    if (t.step) box.append(el("div", t.step, "muted"));
    if (t.todo.length) box.append(el("div", t.todo.map((p) => `${p.done ? "\u2611" : "\u2610"} ${p.text}`).join("\n"), "text"));
    if (t.card) box.append(drawCard(m));
    for (const look of t.looks) {
      const more = el("details");
      more.append(el("summary", look.title), el("div", look.text, "text"));
      box.append(more);
    }
    const aloud = !t.mine && t.state === "done" && Voice.button(openId, m.message_id);
    if (aloud) box.append(aloud);
    for (const note of t.notes) box.append(el("small", note));
    return box;
  }

  function draw() {
    const names = Object.fromEntries(providers.map((p) => [p.provider_id, p.label]));
    renderIf("ask", [openId, chat, names, Voice.state(), ideas], () => {
      const box = $("askChat"), opened = [...box.querySelectorAll("details")].map((d) => d.open);
      if (chat) box.replaceChildren(...chat.messages.map((m) => drawTurn(m, names)));
      else {
        const line = el("div", null, "row");
        line.append(...START.map((text) => { const b = el("button", text); b.onclick = () => send(text); return b; }));
        const found = el("div", null, "row");
        found.append(...ideas.map((x) => { const b = el("button", x.text); b.onclick = () => (x.ask ? send(x.ask) : x.chat_id ? open(x.chat_id) : openTab(x.tab)); return b; }));
        box.replaceChildren(el("p", "Ask about your runs, PCs and limits, or say what you want built. It looks things up by itself. Anything that changes something is a card, and waits for your press.", "muted"), line, ...(ideas.length ? [el("p", "Open right now:", "muted"), found] : []));
      }
      box.querySelectorAll("details").forEach((d, i) => { d.open = !!opened[i]; });  // Keeps what was being read.
      box.scrollTop = box.scrollHeight;
    });
    $("askSend").disabled = busy || waits(chat);
    $("askNew").hidden = $("askRemove").hidden = !chat; $("askStop").hidden = !waits(chat);
  }

  async function loadAsk() {
    clearTimeout(timer);
    Voice.look();
    try {
      const id = openId, [list, found] = await Promise.all([api(path()), id ? api(path(id)) : null]);
      if (openId !== id) return;
      chat = found;
      if (!id) ideas = await api("/assistant/suggestions").catch(() => []);
      renderIf("askList", [list.chats, openId], () => {
        $("askOld").hidden = !list.chats.length;
        $("askList").replaceChildren(...list.chats.map((c) => {
          const pick = el("button", null, "pick");
          pick.append(row(c.title, new Date(c.updated_at * 1000).toLocaleString(), "", c.chat_id === openId ? "open" : ""));
          pick.onclick = () => open(c.chat_id);
          return pick;
        }));
      });
    } catch (err) {
      if (openId && /^404/.test(err.message)) { openId = chat = null; return loadAsk(); }
      say(/^404/.test(err.message) ? "The assistant needs the updated coordinator." : PlanChat.problem(err));
    }
    draw();
    Voice.follow(openId, chat);
    Permits.look();
    const deciding = await Permits.draw(openId);
    if ((waits(chat) || deciding) && !$("p-ask").hidden) timer = setTimeout(loadAsk, 1200);  // Quicker than the page's own poll.
  }

  function open(id) { openId = id; chat = null; say(""); Voice.stop(); $("askOld").open = false; return loadAsk(); }

  async function send(text) {
    if (busy || waits(chat) || !text.trim()) return;
    busy = true; say(""); draw();
    try {
      chat = await post(openId ? path(openId, "messages") : path(), { content: text.trim() });
      openId = chat.chat_id; $("askText").value = "";
    } catch (err) { say(PlanChat.problem(err)); }
    busy = false;
    await loadAsk();
  }

  Voice.on(draw, say);
  $("askSend").onclick = () => send($("askText").value);
  $("askText").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("askText").value); } };
  $("askStop").onclick = async () => { try { await post(path(openId, "stop"), {}); } catch (err) { say(PlanChat.problem(err)); } await loadAsk(); };
  $("askNew").onclick = () => { open(null); $("askText").focus(); };
  $("askRemove").onclick = async () => {
    if (!confirm(`Delete the chat "${chat.title}"? This cannot be undone.`)) return;
    try { await api(path(openId), { method: "DELETE" }); } catch (err) { say(PlanChat.problem(err)); return; }
    await open(null);
  };
  // For live mode, which talks in the same chat.
  const Ask = { current: () => openId, show: (id) => (id === openId ? loadAsk() : open(id)), card: drawCard };
  Object.assign(root, { loadAsk, Ask });
})(typeof window !== "undefined" ? window : globalThis);
