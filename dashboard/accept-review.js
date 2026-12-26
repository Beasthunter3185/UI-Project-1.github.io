// "Accept anyway": overrule a reviewer that blocked good work. Used by Alerts, the map and DAG & Loops.
// The coordinator decides what may be accepted (blocked_reviews in GET /runs/{id}).
(function (root) {
  const MIN = 10, MAX = 300;

  const reviewOf = (run, taskId) => ((run && run.blocked_reviews) || []).find((r) => r.task_id === taskId) || null;
  // The overruling that applies to a task as it is now, not one of an earlier attempt.
  const acceptedFor = (run, task) => (task.status === "done" && task.verdict === "BLOCK"
    && ((run && run.accepted_reviews) || []).find((r) => r.task_id === task.task_id && r.attempt === task.attempt)) || null;
  const request = (runId, review, reason) => ({ path: `/runs/${encodeURIComponent(runId)}/accept-review`,
    body: { task_id: review.task_id, attempt: review.attempt, reason: reason.trim() } });
  // Why it cannot be sent yet, or "".
  const missing = (reason) => (reason.trim().length < MIN ? `Write at least ${MIN} characters.` : "");
  // One readable line from an api() error, whose message is "<status>: <JSON body>".
  function problem(err) {
    const text = String((err && err.message) || err);
    if (/^404: \{"detail":"Not Found"/.test(text)) return "The coordinator needs an update before reviews can be accepted.";
    try { const d = JSON.parse(text.slice(text.indexOf(": ") + 2)).detail; return typeof d === "string" ? d : text; } catch (e) { return text; }
  }

  const pure = { reviewOf, acceptedFor, request, missing, problem, MAX };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // A dialog, not prompt(): the text survives a refused passkey, and the button press right before
  // the passkey question is what Safari asks for.
  function ask(runId, review) {
    const box = el("dialog", null, "ask"), label = el("label", "Why is the work right?"), text = el("textarea");
    const error = el("p", "", "err"), buttons = el("div", null, "row"), send = el("button", "Accept anyway", "primary"), stop = el("button", "Cancel");
    text.rows = 3; text.maxLength = MAX;
    label.append(text);
    error.setAttribute("role", "alert");
    box.setAttribute("aria-label", "Accept anyway");
    box.append(el("h2", "Accept anyway"), el("p", `The ${review.role || "reviewer"} blocked this work:`), el("blockquote", review.problem), label,
      el("small", "Your reason stays in the history of this run. If you publish the work, it is also in the pull request, which everyone can read in a public repo.", "muted"),
      error, buttons);
    buttons.append(send, stop);
    stop.onclick = () => box.close();
    box.onclose = () => box.remove();
    send.onclick = async () => {
      error.textContent = missing(text.value);
      if (error.textContent) return text.focus();
      const r = request(runId, review, text.value);
      send.disabled = true;
      try { await post(r.path, r.body); box.close(); } catch (err) { error.textContent = problem(err); }
      send.disabled = false;
      await refreshAll();
    };
    document.body.append(box);
    box.showModal();
    text.focus();
  }

  root.AcceptReview = { ...pure, ask };
})(typeof window !== "undefined" ? window : globalThis);
