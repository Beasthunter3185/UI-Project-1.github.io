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

// The run story (GET /runs/{id}/story): the headline, what to do next, and every step in order.
async function renderStory(run) {
  const signature = JSON.stringify([run.run_id, run.updated_at, run.stage]);
  if (drawn.story === signature) return;
  drawn.story = signature;
  let story;
  try { story = await api(`/runs/${encodeURIComponent(run.run_id)}/story`); }
  catch (e) { drawn.story = null; $("storyHead").textContent = "The story is not available (is the coordinator updated?)."; return; }
  const head = $("storyHead");
  // A blocked run is explained by the "Why it stopped" card above (briefing.js), so say it only once.
  head.hidden = run.stage === "BLOCKED" && !!Story.reason(run, [], []);
  head.replaceChildren(el("b", story.headline, story.stopped_at ? "failed" : ""));
  if (story.next_step) head.append(el("br"), el("span", story.next_step, "muted"));
  const marks = { ok: "done", warn: "warning", fail: "problem", info: "" };
  $("storyList").replaceChildren(...story.steps.map((s) => {
    const li = el("li", null, `story-${s.tone}`);
    li.append(el("small", `${new Date(s.at * 1000).toLocaleTimeString()} ${s.who}: `), el("span", s.what));
    if (marks[s.tone]) li.title = marks[s.tone];
    return li;
  }));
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
  await renderStory(run);
  const signature = JSON.stringify([run.run_id, run.tasks.map((t) => [t.task_id, t.status, t.attempt, t.failures, t.verdict, t.claimed_by]), run.artifacts.map((a) => a.sha256)]);
  await Briefing.show(run, signature).catch(() => {});  // Optional reads: never stops the timeline.
  if (drawn.timeline === signature) return;
  drawn.timeline = signature;
  await buildTimeline(run);
  SaveCode.show(run, timelineEntries);
  if (timelineEntries.some((e) => e.art && !e.result)) drawn.timeline = null;  // Try those again next time.
}
