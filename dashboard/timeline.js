// Parts tree and attempt comparison (DAG & Loops tab). parts.js groups the tasks. Output text is never parsed as HTML.
// ---- Parts tree -------------------------------------------------------------
const outputCache = new Map();   // artifact_id:sha256 -> parsed output JSON
let timelineEntries = [];
const openRows = new Map();    // What the reader opened or closed, kept across redraws.
const ROLE_ORDER = { developer: 0, tester: 1, contrarian: 2 };
const VERDICT_LINE = /^[#>*_` ]*VERDICT\s*[*_`]*:[*_` ]*(PASS|WARN|FAIL|BLOCK)\b[*_`.! ]*(?:[(\[:;\u2013\u2014]|-\s|$)/i;

async function fetchOutput(runId, art) {
  const key = art.artifact_id + ":" + art.sha256;
  if (!outputCache.has(key)) {
    try { outputCache.set(key, await api(`/runs/${encodeURIComponent(runId)}/artifacts/${art.artifact_id}/download`)); }
    catch (e) { return null; }   // Not uploaded yet, or not readable.
  }
  return outputCache.get(key);
}

function reviewVerdict(text) {
  const lines = String(text || "").trim().split("\n");
  const m = VERDICT_LINE.exec((lines[lines.length - 1] || "").trim());
  return m ? m[1].toUpperCase() : null;
}

// One entry per stored output: the current file per task plus every archived
// earlier version. Within a part, cycle n = the n-th developer version and the reviews
// that came after it (ordered by upload time, then developer -> tester -> contrarian).
async function buildTimeline(run) {
  const byTask = new Map(run.tasks.map((t) => [t.task_id, t]));
  const entries = [];
  for (const art of run.artifacts) {
    const task = byTask.get(art.task_id);
    if (!task || (art.kind !== "output" && art.kind !== "history")) continue;
    const result = await fetchOutput(run.run_id, art);
    entries.push({ art, task, result, final: art.kind === "output", accepted: art.kind === "output" && AcceptReview.acceptedFor(run, task) });
  }
  for (const t of run.tasks) {   // Queued or running work with no output yet.
    if (!entries.some((e) => e.task.task_id === t.task_id)) entries.push({ art: null, task: t, result: null, final: true, accepted: AcceptReview.acceptedFor(run, t) });
  }
  for (const e of entries) e.part = Parts.partOf(e.task, byTask);
  for (const part of new Set(entries.map((e) => e.part))) {
    const mine = entries.filter((e) => e.part === part);
    const devTimes = mine.filter((e) => e.task.role === "developer" && e.art).map((e) => e.art.created_at).sort((a, b) => a - b);
    for (const e of mine) {
      const at = e.art ? e.art.created_at : Infinity;
      e.cycle = Math.max(1, devTimes.filter((t) => t <= at).length || 1);
      if (!e.art && e.task.role === "developer") e.cycle = devTimes.length + 1;
      else if (!e.art) e.cycle = Math.max(1, devTimes.length);
    }
  }
  Parts.numberAttempts(entries);
  entries.sort((a, b) => a.cycle - b.cycle ||
    (ROLE_ORDER[a.task.role] ?? 9) - (ROLE_ORDER[b.task.role] ?? 9) ||
    (a.art ? a.art.created_at : Infinity) - (b.art ? b.art.created_at : Infinity));
  timelineEntries = entries;
  renderTimeline();
}

// Safe formatter: builds DOM nodes from text only; HTML in the text stays text.
function inline(parent, text) {
  const parts = text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/);
  for (const part of parts) {
    if (/^`[^`\n]+`$/.test(part)) { const c = document.createElement("code"); c.className = "inline"; c.textContent = part.slice(1, -1); parent.appendChild(c); }
    else if (/^\*\*[^*\n]+\*\*$/.test(part)) { const b = document.createElement("strong"); b.textContent = part.slice(2, -2); parent.appendChild(b); }
    else if (part) parent.appendChild(document.createTextNode(part));
  }
}

function renderMarkdown(text) {
  const root = document.createElement("div");
  const chunks = String(text || "").split(/^```[^\n]*\n([\s\S]*?)^```[ \t]*$/m);
  chunks.forEach((chunk, i) => {
    if (i % 2 === 1) {   // Fenced code, shown verbatim.
      const pre = document.createElement("pre"), code = document.createElement("code");
      code.textContent = chunk.replace(/\n$/, ""); pre.appendChild(code); root.appendChild(pre);
      return;
    }
    for (const para of chunk.split(/\n{2,}/)) {
      if (!para.trim()) continue;
      const h = /^(#{1,4})\s+(.*)$/.exec(para.trim());
      const node = document.createElement(h ? "h4" : "p");
      inline(node, h ? h[2] : para.replace(/^\n+|\n+$/g, ""));
      root.appendChild(node);
    }
  });
  return root;
}

function copyText(text, btn) {
  const done = () => { const old = btn.textContent; btn.textContent = "Copied"; setTimeout(() => (btn.textContent = old), 1200); };
  if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done); return; }
  const ta = document.createElement("textarea");
  ta.value = text; document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); done(); } catch (e) {}
  ta.remove();
}

// A <details> that stays the way the reader left it.
function fold(key, cls, openByDefault) {
  const box = el("details", null, cls);
  box.open = openRows.has(key) ? openRows.get(key) : openByDefault;
  box.ontoggle = () => openRows.set(key, box.open);
  return box;
}

// The task only knows its present PC, so an earlier output, or one whose task was queued again, names none.
const whoDid = (e) => (!e.art ? e.task.claimed_by || "unclaimed" : e.final ? e.task.claimed_by : null);

// One step: a line saying who did what and how it went. The output opens on click.
function entryCard(e, open) {
  const key = e.task.task_id + (e.art ? ":" + e.art.artifact_id : "");
  const card = open ? el("details") : fold(key, null, false);
  card.className = "step card" + (e.final ? "" : " prior");
  if (open) card.open = true;
  const head = el("summary"), text = e.result ? e.result.response : "";
  head.append(el("b", e.task.role || "task"));
  // The newest output shows the recorded verdict; an older one only has its own last line.
  const verdict = e.final ? e.task.verdict : (e.task.role === "developer" ? null : reviewVerdict(text));
  if (verdict) head.append(el("span", verdict, "pill " + verdict));
  if (e.accepted) head.append(el("span", "accepted by you", "pill WARN"));
  if (!verdict) head.append(el("span", e.final ? e.task.status : "superseded", "pill"));
  if (e.final && e.task.status === "leased" && e.task.verdict) head.append(el("span", "working", "muted"));
  head.append(el("span", [whoDid(e), e.result ? e.result.model : e.task.model].filter(Boolean).join(", "), "muted"));
  if (e.final && e.art && e.task.claimed_at) head.append(el("span", `${Math.max(0, e.art.created_at - e.task.claimed_at).toFixed(1)}s`, "muted"));
  card.append(head);
  if (e.final && e.task.role === "developer" && e.task.payload && e.task.payload.critique) {
    // All of it, not the first lines: the failing test is usually at the end.
    const why = fold(key + ":feedback", "feedback", false), text = e.task.payload.critique;
    why.append(el("summary", "Feedback behind this rework: " + text.replace(/\s+/g, " ").slice(0, 140) + (text.length > 140 ? "…" : "")));
    const pre = el("pre"); pre.textContent = text;
    why.append(pre);
    card.append(why);
  }
  if (e.accepted) card.append(el("p", "You accepted the work anyway: " + e.accepted.reason, "muted"));
  const body = el("div", null, "body");
  if (e.result) {
    const btn = el("button", "Copy Output");
    btn.onclick = () => copyText(text, btn);
    body.append(btn, renderMarkdown(text));
  } else body.textContent = e.art ? "Output could not be read." : e.refused ? "This attempt left no result: its answer was refused, or it ended before one." : "No output yet.";
  card.append(body);
  return card;
}

// One part: its newest attempt as a short list, earlier ones folded away.
function partBox(run, part, alone) {
  const mine = timelineEntries.filter((e) => e.part === part.id);
  // Results alone undercount: an attempt that never got as far as a result still used a try.
  const last = Math.max(1, ...mine.map((e) => e.cycle), ...Story.developers(part.tasks).map(Story.attempts));
  const box = fold(`${run}:${part.id}`, "part", alone || part.state !== "done");
  box.style.marginLeft = `${Math.min(part.depth, 4) * 16}px`;
  const head = el("summary");
  const step = (part.tasks.find((t) => t.bug_step) || {}).bug_step;
  head.append(el("b", (part.id === "main" ? "Whole task" : part.id) + (step === "test" ? " (a test that shows the bug)" : step === "fix" ? " (the fix)" : "")), el("span", part.state, part.state === "blocked" ? "failed" : "muted"),
    el("span", last === 1 ? "1 attempt" : `${last} attempts`, "muted"));
  box.append(head, ...mine.filter((e) => e.cycle === last).map((e) => entryCard(e)));
  if (last > 1) {
    const older = fold(`${run}:${part.id}:earlier`, "earlier", false);
    older.append(el("summary", `Earlier attempts (${last - 1})`));
    for (let cycle = last - 1; cycle >= 1; cycle--) {
      const then = mine.filter((e) => e.cycle === cycle);
      older.append(el("div", `Attempt ${cycle}`, "cycle"), ...(then.length ? then.map((e) => entryCard(e)) : [el("p", "No result: the answer was refused, or the attempt ended before one.", "muted")]));
    }
    box.append(older);
  }
  return box;
}

function renderTimeline() {
  const box = $("timeline"), area = $("cmpArea");
  box.replaceChildren(); area.replaceChildren();
  if (!timelineEntries.length) { box.textContent = "No tasks yet."; return; }
  const tasks = [...new Map(timelineEntries.map((e) => [e.task.task_id, e.task])).values()];
  const parts = Parts.build(tasks);
  for (const part of parts) box.append(partBox(tasks[0].run_id, part, parts.length === 1));
  if (!$("cmpToggle").checked) return;
  for (const part of parts) for (const role of Object.keys(ROLE_ORDER)) {
    const mine = timelineEntries.filter((e) => e.part === part.id && e.task.role === role && e.art);
    const finals = mine.filter((e) => e.final), prior = mine.filter((e) => !e.final)
      .sort((a, b) => b.art.created_at - a.art.created_at);
    if (!finals.length || !prior.length) continue;
    const grid = el("div", null, "cmp");
    for (const e of [prior[0], finals[0]]) { const d = el("div"); d.append(entryCard(e, true)); grid.append(d); }
    area.append(el("div", `${parts.length > 1 ? part.id + ", " : ""}${role}: prior attempt vs final`, "cycle"), grid);
  }
  if (!area.children.length) area.append(el("div", "No earlier attempt to compare yet.", "muted"));
}
