// Shared helpers and the page's one state object. Loaded first.
const $ = (id) => document.getElementById(id);
const short = (id) => (id ? String(id).slice(0, 8) : "");

// Latest replies. runId is the run on show; pinned means the operator picked it.
const App = { nodes: [], limits: null, limitsAt: 0, items: [], runs: [], olderRuns: 0, removedRuns: 0, display: {}, blocked: [], run: null, others: [], schema: null,
              runId: null, pinned: false, scene: null, loaded: false, staleSince: null };

async function api(path, opts = {}) {
  let res = await fetch("/api" + path, opts);
  if (res.status === 428) {  // Needs a passkey (signin.js). Confirmed: the same request once more.
    await confirmPasskey();
    res = await fetch("/api" + path, opts);
  }
  const text = await res.text();
  if (!res.ok) throw new Error(`${res.status}: ${text}`);
  return text ? JSON.parse(text) : null;
}
const post = (path, body, method = "POST") => api(path, {
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

// Everything from the coordinator goes in as text, never innerHTML.
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

// Two-sided list row: [title, note] on the left, [value, note] on the right.
function row(title, note, value, valueNote, valueCls) {
  const line = el("div", null, "item"), left = el("div"), right = el("div");
  left.append(el("b", title), el("small", note));
  right.append(el("span", value, valueCls), el("small", valueNote));
  line.append(left, right);
  return line;
}

// Polls run every few seconds. Redrawing only what changed keeps a tap from landing on a
// button that was just replaced.
const drawn = {};
function renderIf(key, data, draw) {
  const signature = JSON.stringify(data);
  if (drawn[key] === signature) return;
  drawn[key] = signature;
  draw(data);
}
