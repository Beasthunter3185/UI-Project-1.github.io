// Loop timeline and attempt comparison (DAG & Loops tab). Output text is never parsed as HTML.
// ---- Loop timeline ----------------------------------------------------------
const outputCache = new Map();   // artifact_id:sha256 -> parsed output JSON
let timelineEntries = [];
const ROLE_ORDER = { developer: 0, tester: 1, contrarian: 2 };
const VERDICT_LINE = /^[*_ ]*VERDICT\s*:\s*(PASS|WARN|FAIL|BLOCK)[*_. ]*$/i;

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
// earlier version. Cycle n = the n-th developer version and the reviews that
// came after it (ordered by upload time, then developer -> tester -> contrarian).
async function buildTimeline(run) {
  const byTask = new Map(run.tasks.map((t) => [t.task_id, t]));
  const entries = [];
  for (const art of run.artifacts) {
    const task = byTask.get(art.task_id);
    if (!task || (art.kind !== "output" && art.kind !== "history")) continue;
    const result = await fetchOutput(run.run_id, art);
    entries.push({ art, task, result, final: art.kind === "output" });
  }
  for (const t of run.tasks) {   // Queued or running work with no output yet.
    if (!entries.some((e) => e.task.task_id === t.task_id)) entries.push({ art: null, task: t, result: null, final: true });
  }
  const devTimes = entries.filter((e) => e.task.role === "developer" && e.art)
    .map((e) => e.art.created_at).sort((a, b) => a - b);
  for (const e of entries) {
    const at = e.art ? e.art.created_at : Infinity;
    e.cycle = Math.max(1, devTimes.filter((t) => t <= at).length || 1);
    if (!e.art && e.task.role === "developer") e.cycle = devTimes.length + 1;
    else if (!e.art) e.cycle = Math.max(1, devTimes.length);
  }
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

function entryCard(e, anchors) {
  const card = document.createElement("div");
  card.className = "card" + (e.final ? "" : " prior");
  if (anchors) card.id = "task_" + e.task.task_id + (e.final ? "" : "_" + e.art.artifact_id);
  const head = document.createElement("header");
  const add = (text, cls) => { const sp = document.createElement("span"); sp.textContent = text; if (cls) sp.className = cls; head.appendChild(sp); return sp; };
  add(e.task.role || "task").style.fontWeight = "bold";
  add(e.final ? `attempt ${e.task.attempt}` : "earlier attempt", "muted");
  const text = e.result ? e.result.response : "";
  const verdict = e.task.role === "developer"
    ? (e.final ? e.task.verdict : "superseded")
    : (reviewVerdict(text) || (e.final ? e.task.verdict : "superseded"));
  if (verdict) add(verdict, "pill " + verdict);
  else add(e.task.status, "pill");
  if (e.result) add(e.result.model, "muted");
  if (e.final && e.art && e.task.claimed_at) add(`${Math.max(0, e.art.created_at - e.task.claimed_at).toFixed(1)}s`, "muted");
  for (const [label, id] of [["parent", e.task.parent_task_id], ["after", e.task.payload && e.task.payload.after_task_id]]) {
    if (!id) continue;
    const a = document.createElement("a");
    a.className = "link"; a.textContent = `${label} ${short(id)}`;
    a.onclick = () => { const t = document.getElementById("task_" + id); if (t) t.scrollIntoView({ behavior: "smooth", block: "center" }); };
    head.appendChild(a);
  }
  if (e.result) {
    const btn = document.createElement("button");
    btn.textContent = "Copy Output"; btn.onclick = () => copyText(text, btn);
    head.appendChild(btn);
  }
  card.appendChild(head);
  if (e.final && e.task.role === "developer" && e.task.payload && e.task.payload.critique) {
    const c = document.createElement("div");
    c.className = "muted"; c.textContent = "Reviewer feedback behind this rework: " + e.task.payload.critique.slice(0, 600);
    card.appendChild(c);
  }
  const body = document.createElement("div");
  body.className = "body";
  if (e.result) body.appendChild(renderMarkdown(text));
  else body.textContent = e.art ? "Output could not be read." : "No output yet.";
  card.appendChild(body);
  return card;
}

function renderTimeline() {
  const box = $("timeline"), area = $("cmpArea");
  box.replaceChildren(); area.replaceChildren();
  if (!timelineEntries.length) { box.textContent = "No tasks yet."; return; }
  let cycle = 0;
  for (const e of timelineEntries) {
    if (e.cycle !== cycle) {
      cycle = e.cycle;
      const h = document.createElement("div");
      h.className = "cycle"; h.textContent = cycle === 1 ? "Cycle 1" : `Cycle ${cycle} (rework)`;
      box.appendChild(h);
    }
    box.appendChild(entryCard(e, true));
  }
  if ($("cmpToggle").checked) {
    for (const role of Object.keys(ROLE_ORDER)) {
      const mine = timelineEntries.filter((e) => e.task.role === role && e.art);
      const finals = mine.filter((e) => e.final), prior = mine.filter((e) => !e.final)
        .sort((a, b) => b.art.created_at - a.art.created_at);
      if (!finals.length || !prior.length) continue;
      const h = document.createElement("div");
      h.className = "cycle"; h.textContent = `${role}: prior attempt vs final`;
      const grid = document.createElement("div");
      grid.className = "cmp";
      for (const e of [prior[0], finals[0]]) { const d = document.createElement("div"); d.appendChild(entryCard(e, false)); grid.appendChild(d); }
      area.appendChild(h); area.appendChild(grid);
    }
    if (!area.children.length) area.appendChild(el("div", "No earlier attempt to compare yet.", "muted"));
  }
}
