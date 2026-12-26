// DAG & Loops tab: run list. timeline.js draws the parts tree.
function selectRun(id) {  // Pins the run until "Follow newest" is pressed.
  App.pinned = true; App.runId = id;
  openTab("dag");  // Also refreshes.
}
function followNewest() { App.pinned = false; App.runId = null; return refreshAll(); }

function renderRunList() {
  const rows = App.runs.map((r) => ({ id: r.run_id, topic: r.topic, state: r.stage === "BLOCKED" ? "BLOCKED" : `${r.stage}, ${r.status}`,
    status: r.status, at: new Date(r.created_at * 1000).toLocaleString(), current: r.run_id === App.runId }));
  renderIf("runs", { rows, pinned: App.pinned }, () => {
    $("follow").hidden = !App.pinned;
    $("runList").replaceChildren(...(rows.length ? rows.map((r) => {
      const button = el("button", null, "pick");
      button.setAttribute("aria-current", r.current);
      button.append(row(r.topic, `${short(r.id)}, ${r.at}`, r.state, r.current ? "showing" : "", r.status));
      button.onclick = () => selectRun(r.id);
      return button;
    }) : [el("p", "No runs yet. Start one under Deploy.", "muted")]));
  });
}

async function renderRuns() {
  renderRunList();
  const run = App.run;
  $("runDetail").hidden = !run;
  if (!run) return;
  $("runTitle").textContent = run.topic;
  $("runInfo").textContent = `${short(run.run_id)}, ${run.tasks.length} task(s), up to ${run.max_retries} retries`;
  $("runJson").href = `/api/runs/${encodeURIComponent(run.run_id)}`;
  if ($("p-dag").hidden) return;  // Outputs are downloaded only while they can be seen.
  const signature = JSON.stringify([run.run_id, run.tasks.map((t) => [t.task_id, t.status, t.attempt, t.failures, t.verdict, t.claimed_by]), run.artifacts.map((a) => a.sha256)]);
  await Briefing.show(run, signature).catch(() => {});  // Optional reads: never stops the timeline.
  if (drawn.timeline === signature) return;
  drawn.timeline = signature;
  await buildTimeline(run);
  SaveCode.show(run, timelineEntries);
  if (timelineEntries.some((e) => e.art && !e.result)) drawn.timeline = null;  // Try those again next time.
}
