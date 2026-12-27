// The end of a run (DAG & Loops tab): the closing report and "This is wrong". The report is worked out by the
// coordinator from its records (closing_report.py). Server text goes in with textContent only.
const Closing = (() => {
  let shown = null;

  function report(sections) {
    const card = el("div", null, "card closing");
    card.append(el("b", "Closing report"));
    for (const s of sections) {
      const list = el("ul");
      list.append(...s.lines.map((line) => el("li", line)));
      card.append(el("h4", s.title), list);
    }
    return card;
  }

  function fixForm(run) {
    const box = el("details", null, "card"), label = el("label", "What is wrong, or what should be different "), text = el("textarea"), go = el("button", "Start the fix", "primary"), err = el("span", "", "err");
    text.rows = 3; text.maxLength = 4000; text.id = "fixText"; go.id = "fixStart"; err.setAttribute("role", "alert");
    label.append(text);
    const line = el("label", null, "check"), reviews = el("input"), had = !!(run.spec && (run.spec.orchestration || run.spec.loop_schema));
    reviews.type = "checkbox"; reviews.id = "fixReviews"; reviews.checked = had;
    line.append(reviews, " Review with tester, then contrarian" + (had ? "" : " (off, as in this run)"));
    const note = run.repo_id ? "It starts from the finished branch, on the same PC, with the same checks. It may change any file in the repo."
      : "It gets the finished text, its goal and its last review.";
    box.append(el("summary", "Something is wrong with it"), el("p", `Makes a new run. ${note} This run stays as it is.`, "muted"), label, line, el("div", null, "row"));
    box.lastChild.append(go, err);
    go.onclick = async () => {
      if (!text.value.trim()) { err.textContent = "Write what is wrong first."; return; }
      go.disabled = true; err.textContent = "";
      try { selectRun((await start(run.run_id, text.value, reviews.checked)).run_id); text.value = ""; } catch (e) { err.textContent = e.message; } finally { go.disabled = false; }
    };
    return box;
  }

  const start = (id, text, reviews) => post(`/runs/${encodeURIComponent(id)}/fix`, { text, ...(reviews === undefined ? {} : { chain_reviews: reviews }) });

  async function show(run) {
    const key = `${run.run_id} ${run.status} ${run.updated_at}`;
    if (shown === key) return;
    const found = run.status === "completed" ? await api(`/runs/${encodeURIComponent(run.run_id)}/report`) : null;
    if (App.runId && App.runId !== run.run_id) return;  // Another run was opened meanwhile.
    shown = key;
    $("closing").replaceChildren(...(found ? [report(found.sections), fixForm(run)] : []));
  }

  return { show, start };
})();
