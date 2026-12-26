// The "Before it starts" list and the "Why it stopped" line at the top of a run (DAG & Loops tab).
// Server text goes in with textContent only. Both reads are optional: an older coordinator has neither.
const Briefing = (() => {
  let box = null, asked = { key: null, at: 0 }, items = [], gates = [];
  const PREFLIGHT_SECONDS = 15;  // The server also caches GitHub, but there is no need to ask every poll.

  function mount() {
    if (box && box.isConnected) return box;
    box = el("div", null, "briefing");
    const detail = $("runDetail"), parts = [...detail.children].find((c) => c.tagName === "H3");
    detail.insertBefore(box, parts || null);
    return box;
  }

  async function fetchAll(run, signature) {
    const id = encodeURIComponent(run.run_id), again = asked.key !== run.run_id || performance.now() - asked.at > PREFLIGHT_SECONDS * 1000;
    if (again) {
      items = await api(`/runs/${id}/preflight`).catch(() => []);
      asked = { key: run.run_id, at: performance.now() };
    }
    if (again || asked.signature !== signature) {
      gates = await api(`/runs/${id}/gates`).catch(() => []);
      asked.signature = signature;
    }
  }

  function draw(run) {
    const out = mount(), why = Story.reason(run, gates, items);
    out.replaceChildren();
    if (why) {
      const card = el("div", null, "card why " + why.tone);
      card.append(el("b", "Why it stopped"), el("p", why.text), el("p", why.next, "muted"));
      for (const review of run.blocked_reviews || []) {
        const accept = el("button", review.part === "main" ? "Accept anyway" : `Accept ${review.part} anyway (${review.role})`);
        accept.onclick = () => AcceptReview.ask(run.run_id, review);
        card.append(accept);
      }
      out.append(card);
    }
    if (!items.length) return;
    const card = el("div", null, "card pre");
    card.append(el("b", "Before it starts"));
    for (const r of Story.rows(items)) {
      const line = el("div", null, "pre-row " + r.level);
      line.append(el("span", r.label, "pre-tag"), el("span", r.text));
      if (r.detail) line.append(el("small", r.detail));
      card.append(line);
    }
    out.append(card);
  }

  async function show(run, signature) {
    if (!run || $("p-dag").hidden) return;
    await fetchAll(run, signature);
    draw(run);
  }

  return { show };
})();
