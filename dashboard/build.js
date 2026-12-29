// Build tab: one box for what you want, and two ways to start. plan-chat.js handles "Plan it first".
(function (root) {
  const TITLE = 200, MAX = 8000;  // A run's title is short; a longer text goes along as the task itself.

  // --- pure (tested under node) -------------------------------------------------
  // The first sentence or line that fits, for a text that is too long to be a title.
  function title(text) {
    const all = text.trim().replace(/\s+/g, " ");
    if (all.length <= TITLE) return all;
    const first = text.trim().split(/\n|(?<=[.!?])\s/)[0].trim().replace(/\s+/g, " ");
    return first.length <= TITLE ? first : first.slice(0, TITLE - 3).replace(/\s+\S*$/, "") + "...";
  }
  // form: { text, repo, checks, reviews, retries, models }. Throws the sentence to show.
  function request(form) {
    const text = form.text.trim(), topic = title(text);
    if (!text) throw new Error("Say what you want built first.");
    if (form.repo && !form.checks.length) throw new Error("Tick at least one check under Options. Work on a repo is never taken without one.");
    return { topic, chain_reviews: form.reviews, max_retries: Math.min(10, Math.max(0, parseInt(form.retries, 10) || 0)), ...form.models,
      ...(text.replace(/\s+/g, " ") === topic ? {} : { spec: { prompt: text, goal: text } }),  // The goal is what reviewers judge.
      ...(form.repo ? { repo_id: form.repo, stop_hook_policy: { checks: form.checks.map((name) => ({ name })) } } : {}) };
  }
  // The folded Options line says what applies without opening it.
  const about = (form, model) => [model, form.reviews ? "reviews on" : "no reviews", `${parseInt(form.retries, 10) || 0} retries`,
    ...(form.repo ? [form.checks.length ? "checks: " + form.checks.join(", ") : "no check ticked"] : [])].join(", ");

  const pure = { title, request, about, MAX };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let repos = [], picker = null, checksFor = null;
  const say = (text) => { $("buildErr").textContent = text; };
  const repo = () => repos.find((r) => r.repo_id === $("buildRepo").value) || null;
  const form = () => ({ text: $("topic").value, repo: $("buildRepo").value, reviews: $("chainReviews").checked, retries: $("maxRetries").value,
    checks: [...document.querySelectorAll("#buildChecks input:checked")].map((i) => i.value) });

  function refresh() {
    if (!picker) return;
    picker.draw();
    const ids = repo() ? [repo().repo_id] : [], checks = ids.length ? ModelLists.checks(ids) : [];
    const key = JSON.stringify([$("buildRepo").value, checks]);
    if (key !== checksFor) {
      checksFor = key;
      const start = ModelLists.defaults(ids);
      $("buildChecks").replaceChildren(...checks.map((name) => {
        const line = el("label", null, "check"), tick = el("input");
        tick.type = "checkbox"; tick.value = name; tick.checked = start.includes(name); tick.onchange = refresh;
        line.append(tick, ` Check with ${name}`);
        return line;
      }));
    }
    const text = "(" + about(form(), picker.box.querySelector("select").selectedOptions[0].text) + ")";
    if ($("optionsState").textContent !== text) $("optionsState").textContent = text;
  }

  // From plan-chat.js on every poll of this tab.
  function show(list) {
    repos = list; ModelLists.know(list);
    if (!picker) { picker = Choices.picker(() => (repo() ? [repo()] : [])); $("buildModels").append(picker.box); picker.box.onchange = refresh; }
    refresh();
  }

  async function start() {
    say("");
    if (!picker) { say("Still reading your repos and models. Press again in a moment."); return false; }
    let body;
    try { body = request({ ...form(), models: picker.value() }); } catch (err) { say(err.message); return false; }
    if (body.repo_id && !confirm(`Start on ${repo().name} right away? Your PC runs the checks on code a model wrote. The work stays on its own branch; ${repo().default_branch} is not changed.`)) return false;
    $("start").disabled = true;
    try {
      const run = await post("/runs", body);
      $("topic").value = "";
      App.pinned = false; App.runId = run.run_id;
      openTab("stage");
      await refreshAll();
      $("start").disabled = false;
      return true;
    } catch (err) { say(PlanChat.problem(err)); }
    $("start").disabled = false;
    return false;
  }

  // From the assistant's cards (assistant.js). False if the operator keeps what they were writing.
  async function fill(text, repoId) {
    openTab("build");
    await PlanChat.open(null);
    const now = $("topic").value.trim();
    if (now && now !== text && !confirm("Replace the text that already stands under Build?")) return false;
    $("topic").value = text; $("buildRepo").value = repoId; $("buildRepo").onchange();
    return true;
  }
  $("start").onclick = start;
  for (const id of ["chainReviews", "maxRetries"]) $(id).addEventListener("change", refresh);
  root.Build = { ...pure, show, repo, fill, start };
})(typeof window !== "undefined" ? window : globalThis);
