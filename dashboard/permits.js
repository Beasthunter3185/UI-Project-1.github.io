// The assistant's questions for permission, as a window on any tab, and the changes it made in a chat:
// look at them, then Keep or Throw away. Everything shown here was written by the coordinator's code.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  const KIND = { "+": "plus", "-": "minus", "@": "place" };
  // A diff, line by line, with what each line is.
  function lines(diff) {
    return diff.split("\n").filter((l) => !/^(index |new file mode|deleted file mode|similarity |--- |\+\+\+ )/.test(l))
      .map((l) => (l.startsWith("diff --git ") ? { kind: "file", text: l.replace(/^diff --git a\/(.*) b\/.*$/, "$1") } : { kind: KIND[l[0]] || "", text: l }));
  }
  const minutes = (until, now) => Math.max(0, Math.ceil((until - now) / 60));
  // What stands above the changes.
  function summary(s) {
    const n = s.files.length, name = s.repo;
    if (!n && s.status === "open") return `Looked at the app of ${name} on ${s.node_id}; nothing was changed`;
    return { open: `Changed ${n} file${n === 1 ? "" : "s"} in a copy of ${name} on ${s.node_id}`, keeping: `${s.node_id} is putting the changes into ${name}...`, kept: `Kept: the changes are in ${name} on ${s.node_id}`,
      dropping: `${s.node_id} is throwing the changes away...`, dropped: `Thrown away: the changes to ${name}` }[s.status];
  }
  function checks(s) {
    const names = Object.keys(s.checks);
    if (!names.length) return "No check was run on these changes.";
    return names.map((k) => `${k} ${s.checks[k].status}${s.checks[k].current ? "" : " (before the last change)"}`).join(", ");
  }
  const pure = { lines, minutes, summary, checks };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let shown = null, later = new Set(), busy = false;
  const problem = (err) => PlanChat.problem(err);

  function show(p) {
    shown = p.permit_id;
    $("permitTitle").textContent = p.title;
    $("permitLines").replaceChildren(...p.lines.map((l) => el("div", l)));
    $("permitText").textContent = p.text; $("permitText").hidden = !p.text;
    $("permitChatMeans").textContent = `"Allow for this chat": ${p.for_chat}`;
    $("permitLeft").textContent = `Without an answer it ends in ${minutes(p.expires_at, Date.now() / 1000)} min.`;
    $("permitErr").textContent = "";
    if (!$("permit").open) $("permit").showModal();
    $("permitNo").focus();  // Enter must never allow something by accident.
  }

  async function look() {
    const open = await api("/assistant/permits").catch(() => []);  // An older coordinator has none.
    const next = open.find((p) => !later.has(p.permit_id));
    $("askLater").hidden = !open.length || !!next;
    if (busy) return;
    if (!next) { shown = null; if ($("permit").open) $("permit").close(); return; }
    if (next.permit_id !== shown) show(next);
    else $("permitLeft").textContent = `Without an answer it ends in ${minutes(next.expires_at, Date.now() / 1000)} min.`;
  }

  async function say(answer) {
    const id = shown;
    busy = true; $("permitErr").textContent = "";
    for (const b of ["permitOnce", "permitChat", "permitNo"]) $(b).disabled = true;
    try {
      await post(`/assistant/permits/${encodeURIComponent(id)}`, { answer });
      shown = null; $("permit").close();
    } catch (err) { $("permitErr").textContent = problem(err); }
    for (const b of ["permitOnce", "permitChat", "permitNo"]) $(b).disabled = false;
    busy = false;
    await look();
    loadAsk();
  }

  function diffBox(s) {
    const box = el("div", null, "diff");
    for (const l of lines(s.diff)) box.append(el("div", l.text || " ", l.kind));
    return box;
  }
  async function decide(s, what, button) {
    if (what === "drop" && !confirm("Throw these changes away? This cannot be undone.")) return;
    button.disabled = true; $("askErr").textContent = "";
    try { await post(`/assistant/workspaces/${encodeURIComponent(s.workspace_id)}/${what}`, what === "keep" ? { head_sha: s.head_sha } : {}); }
    catch (err) { $("askErr").textContent = problem(err); }
    await loadAsk();
  }

  function space(s) {
    const box = el("div", null, "card"), closed = s.status === "kept" || s.status === "dropped";
    box.append(el("strong", summary(s)));
    if (!closed && s.files.length) box.append(el("div", checks(s), "muted"));
    if (s.tests_changed.length) box.append(el("div", `Existing tests were changed: ${s.tests_changed.join(", ")}. Look at that closely.`, "err"));
    if (s.reason) box.append(el("div", s.reason, closed ? "muted" : "err"));
    if (!closed && s.files.length) {
      const more = el("details");
      more.append(el("summary", "Show the changes"), diffBox(s));
      box.append(more);
    }
    if (s.picture) {
      const look = el("details"), img = el("img");
      img.alt = `The app of ${s.repo}`; img.className = "shot";
      look.append(el("summary", s.picture === "now" ? "Show the app" : "Show the app (before the last change)"), img);
      look.ontoggle = async () => {
        if (!look.open || img.src) return;
        try { img.src = "data:image/jpeg;base64," + (await api(`/assistant/workspaces/${encodeURIComponent(s.workspace_id)}/picture`)).jpeg; }
        catch (err) { $("askErr").textContent = problem(err); }
      };
      box.append(look);
    }
    const log = el("details");
    log.append(el("summary", "What was asked and done"), ...s.log.map((e) => el("div", `${new Date(e.at * 1000).toLocaleTimeString()}  ${e.what}`, "muted")));
    box.append(log);
    if (s.status === "open" && s.files.length) {
      const line = el("div", null, "row"), keep = el("button", "Keep", "primary"), drop = el("button", "Throw away");
      keep.disabled = drop.disabled = s.busy;
      keep.onclick = () => decide(s, "keep", keep); drop.onclick = () => decide(s, "drop", drop);
      line.append(keep, drop, el("span", s.busy ? "The assistant is still at work." : `Keep puts them into your folder ${s.repo}.`, "muted"));
      box.append(line);
    }
    return box;
  }
  // Below the chat. Waiting for a PC to finish counts as busy, so that the page asks again soon.
  async function draw(chatId) {
    const found = chatId ? await api(`/assistant/chats/${encodeURIComponent(chatId)}/workspaces`).catch(() => []) : [];
    renderIf("spaces", [chatId, found], () => {
      const box = $("askSpaces"), opened = [...box.querySelectorAll("details")].map((d) => d.open);
      box.replaceChildren(...found.map(space));
      box.querySelectorAll("details").forEach((d, i) => { d.open = !!opened[i]; });
    });
    return found.some((s) => s.status === "keeping" || s.status === "dropping");
  }

  $("permitOnce").onclick = () => say("once");
  $("permitChat").onclick = () => say("chat");
  $("permitNo").onclick = () => say("no");
  // Closing the window is no answer; the button below the chat brings it back.
  $("permit").addEventListener("cancel", () => { if (shown) later.add(shown); shown = null; $("askLater").hidden = false; });
  $("askLater").onclick = () => { later = new Set(); look(); };
  root.Permits = { look, draw };
})(typeof window !== "undefined" ? window : globalThis);
