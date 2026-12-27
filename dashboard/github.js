// GitHub section of the Settings tab: register a repo, check the connection, publish finished work.
(function (root) {
  const badge = (v) => !v.configured ? "Off. The coordinator needs PUBLISHER_AUTH_TOKEN."
    : v.online ? "Publisher is running." : v.last_seen
      ? `Publisher is not running. Last seen ${new Date(v.last_seen * 1000).toLocaleString()}.`
      : "Publisher is not running. Start it with: python -m publisher";
  // The newest request for a part decides what its button says.
  function partState(part, jobs) {
    const last = jobs.find((j) => j.task_id === part.task_id);
    const busy = !!last && (last.status === "queued" || last.status === "running");
    return { busy, canPublish: !busy && !!part.github };
  }
  // Before a request is even made: is the saved folder one the running publisher can see?
  function folderNote(repo, folders) {
    if (!repo || !folders) return "";
    return folders.includes(repo.root_path) ? `The publisher sees the folder ${repo.root_path}.`
      : `The publisher does not see a git repo called ${repo.root_path}. It sees: ${folders.join(", ") || "none"}.`;
  }
  const link = (url) => (/^https:\/\/github\.com\/[\w./-]+\/pull\/\d+$/.test(url || "") ? url : null);
  const pure = { badge, partState, folderNote, link };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  let repos = [], folders = null;
  const say = (text, bad) => { $("ghMsg").textContent = text; $("ghMsg").className = bad ? "err" : "muted"; };
  const chosen = () => repos.find((r) => r.repo_id === $("ghRepo").value);

  function pickRepo() {
    const r = chosen();
    $("ghName").value = r ? r.name : ""; $("ghFolder").value = r ? r.root_path : "";
    $("ghUrl").value = (r && r.url) || ""; $("ghBranch").value = r ? r.default_branch : "main"; $("ghCloud").checked = !!r && r.allow_cloud_review;
    for (const id of ["ghName", "ghFolder", "ghBranch"]) $(id).disabled = !!r;  // Fixed once saved.
    $("ghCheck").disabled = !r || !r.url;
    $("ghRemove").disabled = !r;
    say(folderNote(r, folders));
  }

  // Only the entry in the list: no folder and nothing on GitHub is touched.
  const removeRepo = () => act($("ghRemove"), async () => {
    const r = chosen();
    if (!confirm(`Remove ${r.name} from this list? The folder on the PC and the repo on GitHub stay as they are.`)) return;
    await api(`/repos/${encodeURIComponent(r.repo_id)}`, { method: "DELETE" });
    fillRepos(await api("/repos"));
    say(`Removed ${r.name}. You can add it again with the right folder.`);
  });

  function fillRepos(list) {
    repos = list;
    renderIf("ghRepos", list, () => {
      const keep = $("ghRepo").value;
      $("ghRepo").replaceChildren(new Option("Add a repo", ""), ...list.map((r) => new Option(r.name, r.repo_id)));
      $("ghRepo").value = list.some((r) => r.repo_id === keep) ? keep : "";
      if ($("ghRepo").value !== keep) pickRepo();
      $("ghCheck").disabled = !chosen() || !chosen().url;
    });
  }

  // The picker tells only the folder's name, which is all the coordinator may know.
  async function pickFolder() {
    const dir = await Folders.pick("agent-repos", "read");
    if (!dir) return;
    const [config, origin, head] = await Promise.all(["config", "refs/remotes/origin/HEAD", "HEAD"].map((f) => Folders.read(dir, ".git/" + f)));
    if (config === null) return say(`${dir.name} is not a git repo. Choose the repo's own folder, the one with your project in it.`, true);
    const known = repos.find((r) => r.root_path === dir.name), facts = Folders.gitFacts(config, origin, head);
    $("ghRepo").value = known ? known.repo_id : ""; pickRepo();
    if (!known) { $("ghName").value = Folders.shortName(dir.name); $("ghFolder").value = dir.name; $("ghBranch").value = facts.branch; }
    if (facts.url) $("ghUrl").value = facts.url;
    say(!facts.url ? "This folder has no GitHub address yet. Enter it, then save." : known ? "Already saved. Press Check connection." : "Filled in. Check it, then save. It must lie directly in the repo folder of the PC that does the work.");
  }

  async function act(button, work) {
    button.disabled = true;
    try { await work(); } catch (err) { say(err.message, true); }
    button.disabled = button.id === "ghRemove" ? !chosen() : false;
    await loadGithub();
  }

  const saveRepo = () => act($("ghSave"), async () => {
    const r = chosen(), url = $("ghUrl").value.trim(), cloud = $("ghCloud").checked;
    if (!/^https:\/\/github\.com\/[^/]+\/[^/]+$/.test(url)) throw new Error("The address looks like https://github.com/owner/name");
    const saved = r ? await post(`/repos/${encodeURIComponent(r.repo_id)}`, { url, allow_cloud_review: cloud }, "PATCH")
      : await post("/repos", { name: $("ghName").value.trim(), root_path: $("ghFolder").value.trim(), url,
                               default_branch: $("ghBranch").value.trim() || "main", allow_cloud_review: cloud });
    fillRepos(await api("/repos"));
    $("ghRepo").value = saved.repo_id; pickRepo();
    say(`Saved ${saved.name}.`);
  });

  const checkRepo = () => act($("ghCheck"), async () => {
    await post("/publish/check", { repo_id: $("ghRepo").value });
    say("Asked the publisher. The answer appears under Requests.");
  });

  function publish(part, button) {
    const pr = $("ghPr").checked;
    if (!confirm(`Push this work to ${part.github} as ${part.branch}${pr ? " and open a draft pull request" : ""}? In a public repo everyone can read it. ${part.default_branch} is not changed.`)) return;
    act(button, async () => {
      await post("/publish", { task_id: part.task_id, open_pr: pr });
      say("Asked the publisher. The answer appears under Requests.");
    });
  }

  function partCard(part, jobs) {
    const s = partState(part, jobs), card = el("div", null, "card"), button = el("button", s.busy ? "Publishing" : "Publish");
    button.disabled = !s.canPublish;
    button.onclick = () => publish(part, button);
    card.append(row(part.topic, `${part.repo_name}, part ${part.part}, commit ${short(part.head_sha)}`, part.github || "no GitHub address", part.branch), button);
    return card;
  }

  function jobRow(j) {
    const line = row(j.kind === "check" ? `Check ${j.repo_name}` : `Publish ${j.repo_name}, ${j.branch}`,
      j.message || "Waiting for the publisher.", j.status, new Date(j.created_at * 1000).toLocaleString(), j.status);
    if (link(j.pr_url)) {
      const a = el("a", "Open pull request", "link");
      a.href = link(j.pr_url); a.target = "_blank"; a.rel = "noopener";
      line.firstChild.append(a);
    }
    if (j.status === "queued") {
      const stop = el("button", "Cancel");
      stop.onclick = () => act(stop, async () => { await post(`/publish/jobs/${encodeURIComponent(j.job_id)}/cancel`, {}); say("Request cancelled."); });
      line.lastChild.append(stop);
    }
    return line;
  }

  async function loadGithub() {
    if (!$("github").open) return;
    try {
      const [view, list] = await Promise.all([api(`/publish?short=true&more=${Lists.wanted("jobs")}`), api("/repos")]);
      folders = view.folders || null;
      fillRepos(list);
      $("ghState").textContent = badge(view);
      renderIf("ghReady", [view.ready, view.jobs.map((j) => [j.task_id, j.status])], () => $("ghReady").replaceChildren(
        ...(view.ready.length ? view.ready.map((p) => partCard(p, view.jobs)) : [el("p", "Nothing new to publish. Finished work on a repo appears here once.", "muted")])));
      $("ghClear").hidden = !view.jobs.some((j) => j.status === "failed" || (j.status === "done" && j.kind === "check"));
      renderIf("ghJobs", [view.jobs, view.older, Lists.wanted("jobs")], () => $("ghJobs").replaceChildren(
        ...(view.jobs.length ? view.jobs.map(jobRow) : [el("p", "No requests yet.", "muted")]), ...Lists.buttons("jobs", view.older || 0, loadGithub)));
    } catch (err) {
      $("ghState").textContent = /^404/.test(err.message) ? "GitHub publishing needs the updated coordinator." : err.message;
    }
  }

  $("ghPick").onclick = () => pickFolder().catch((err) => say(err.message, true)); $("ghPick").disabled = !Folders.supported; $("ghPick").title = Folders.supported ? "" : Folders.WHY_NOT;
  $("ghRepo").onchange = pickRepo; $("ghSave").onclick = saveRepo; $("ghCheck").onclick = checkRepo; $("ghRemove").onclick = removeRepo;
  $("ghClear").onclick = () => act($("ghClear"), async () => { await post("/publish/clear", {}); say("List tidied. Published work stays in it."); });
  $("github").ontoggle = loadGithub;
  root.loadGithub = loadGithub;
})(typeof window !== "undefined" ? window : globalThis);
