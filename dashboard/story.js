// What happened to a run, in plain words. Pure: briefing.js draws it. Test names and output are only ever text.
(function (root) {
  const FAILED = /^(?:FAILED|ERROR) (\S+)/gm;
  const LEVEL = { ok: "ok", warn: "heads-up", fail: "problem", info: "note" };

  const names = (output) => [...new Set([...String(output || "").matchAll(FAILED)].map((m) => m[1]))];
  const developers = (tasks) => tasks.filter((t) => t.role === "developer" || (!t.role && !(t.payload && t.payload.review)));

  // Rejected attempts plus the one that is running or passed. The number of results alone undercounts.
  function attempts(task) {
    const tries = (task.failures || 0) + (task.status === "done" || task.status === "leased" ? 1 : 0);
    return Math.max(tries, task.status === "queued" ? 0 : 1);
  }

  // The newest failed check output of a task: { names, output, check } or null.
  function lastFailure(gates, task) {
    const mine = (gates || []).filter((g) => g.task_id === task.task_id && g.status !== "passed" && !g.known);
    if (!mine.length) return null;
    const newest = Math.max(...mine.map((g) => g.attempt)), now = mine.filter((g) => g.attempt === newest);
    return { check: now.map((g) => g.check_name).join(", "), output: now.map((g) => g.output).join("\n\n"),
      names: [...new Set(now.flatMap((g) => names(g.output)))] };
  }

  // The review's own problem list on one short line. Finds the list the way handoff_notes.problems does.
  function problem(review) {
    const parts = String(review).split(/^[#>*\s_`]*PROBLEMS(?:[\s*_`]*:[*_`]*|[ \t*_`]*$)/im);
    const line = parts[parts.length - 1].replace(/^[#>*\s_`]*VERDICT\b[\s\S]*/im, "").replace(/\s+/g, " ").trim();
    return line.length > 300 ? line.slice(0, 300) + "…" : line;
  }

  // { tone, text, next } for a run that stopped, otherwise null.
  function reason(run, gates, items) {
    if (!run || run.stage !== "BLOCKED") return null;
    const task = developers(run.tasks).find((t) => t.status === "failed") || run.tasks.find((t) => t.status === "failed");
    if (!task) return { tone: "fail", text: "The run is blocked.", next: "Open Alerts to see what it needs." };
    if (task.verdict === "BLOCK" && task.payload && task.payload.review) {
      const review = (run.blocked_reviews || []).find((r) => r.task_id === task.task_id);
      return review ? { tone: "warn", text: `The ${review.role || "reviewer"} blocked the work: ${review.problem}`,
        next: "Read the review below. If the reviewer is wrong, accept the work anyway. Unblock only asks the reviewer again. If the reviewer is right, Remove this run and make a new one with a clearer task." }
        : { tone: "fail", text: `The ${task.role || "review"} step ended without a usable verdict.`, next: "Unblock asks the reviewer again. If it keeps happening, pick another model for that role." };
    }
    const bad = lastFailure(gates, task), before = new Set((items || []).flatMap((i) => i.names || []));
    const critique = (task.payload && task.payload.critique) || "";
    const behind = (items || []).some((i) => i.id === "github" && i.level === "warn");
    const tail = behind ? " Your PC may also be behind GitHub: run git pull in the repo folder first." : "";
    if (bad && task.bug_step === "test") return { tone: "fail", text: "No test was found that shows this bug every time. The last try said: " + String(bad.output).split("\n")[0].slice(0, 300),
      next: "Say in the goal what is wrong, how to see it and what should happen instead, in a copy of the plan. Unblock tries again with fresh attempts." };
    if (bad && bad.names.length && bad.names.every((n) => before.has(n)))
      return { tone: "warn", text: `These tests already failed before any agent changed anything: ${bad.names.join(", ")}. The change did not cause it.`,
        next: "Fix them in the repo, then Remove this run and make a new one. Unblock would start from the same commit." + tail };
    const refused = /your change was not applied: (.*)/.exec(critique);
    if (refused && /is an existing test/.test(refused[1])) return { tone: "fail", text: `The model tried to change an existing test: ${refused[1].split("\n")[0].slice(0, 200)}`,
      next: "Existing tests are protected, so that no model can pass by changing them. Read the last review: if it wants that test changed and you agree, change it yourself. Otherwise Remove this run, or start a new one with a clearer task." };
    if (refused) return { tone: "fail", text: `The model's answer was refused: ${refused[1].split("\n")[0].slice(0, 200)}`,
      next: "Check the list of files it may change, or pick another model. Unblock tries again with fresh attempts." };
    if (bad && bad.names.length) return { tone: "fail", text: `The change made ${bad.names.length === 1 ? "a test" : bad.names.length + " tests"} fail: ${bad.names.slice(0, 5).join(", ")}.`,
      next: "Open the developer step to read the output. Unblock tries again with fresh attempts." + tail };
    if (bad) return { tone: "fail", text: `The ${bad.check} check failed after the change.`, next: "Open the developer step to read the output." + tail };
    // No check failed, so a reviewer sent it back each time. Say what the last one named.
    if (critique && run.tasks.some((t) => t.parent_task_id === task.task_id && t.status === "failed" && t.verdict === "FAIL"))
      return { tone: "fail", text: `The reviewers rejected the work ${task.failures || 1} time(s) and the retries are used up. The last review said: ${problem(critique)}`,
        next: "Read the last review below. If the task was unclear, copy the plan or start a new run with a clearer goal. Unblock tries the same task again with fresh attempts." };
    return { tone: "fail", text: "A task failed after its retries.", next: "Open the failed step for the reason, then Unblock or Remove." + tail };
  }

  const rows = (items) => (items || []).map((i) => ({ level: i.level, label: LEVEL[i.level] || "note", text: i.title, detail: i.detail || "" }));

  const api = { names, attempts, lastFailure, problem, reason, rows, developers };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Story = api;
})(typeof window !== "undefined" ? window : globalThis);
