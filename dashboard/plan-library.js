// Build tab, plans: rename, copy, archive and restore a plan, and the list of archived ones. Loaded after plan-chat.js.
(function (root) {
  const LIMIT = 200;
  const box = el("details"), list = el("div"), rename = PlanParts.button("Rename", askTitle), copy = PlanParts.button("Copy as a new plan", copyPlan);
  let session = null, drawnList = "";
  box.append(el("summary", "Archived plans"), list);
  $("planList").after(box);
  box.ontoggle = () => showArchived();
  $("planArchive").before(rename, copy);

  function askTitle() {
    const title = prompt("New title", session.title);
    if (title === null || !title.trim() || title.trim() === session.title) return;
    PlanChat.act((path) => post(path, { title: title.trim() }, "PATCH"));
  }

  async function copyPlan() {
    let made = null;
    await PlanChat.act(async (path) => {
      if (!PlanDraft.clean()) throw new Error("Save or discard your changes to this plan first.");
      made = await post(path + "/copy", {});
    });
    if (made) await PlanChat.open(made.session_id);
  }

  $("planArchive").onclick = () => {
    const archived = session.status === "archived";
    if (!archived && !confirm("Archive this plan? It leaves the list. You can restore it under Archived plans. A run it started is not affected."
      + (PlanDraft.clean() ? "" : " Your unsaved changes are lost."))) return;
    PlanChat.act(async (path) => {
      await post(path + (archived ? "/restore" : "/archive"), {});
      PlanDraft.forget();
      if (!archived) PlanChat.close();
    });
  };

  async function showArchived() {
    if (!box.open) return;
    try {
      const plans = (await api(`/schematics?archived=true&limit=${LIMIT}`)).filter((p) => p.status === "archived");
      const now = JSON.stringify(plans);
      if (now === drawnList) return;  // Polled: never replace a button under a finger.
      drawnList = now;
      list.replaceChildren(...plans.map((p) => {
        const line = row(p.title, `last changed ${new Date(p.updated_at * 1000).toLocaleDateString()}, version ${p.latest_version}`, "", ""), see = PlanParts.button("Open", () => PlanChat.open(p.session_id));
        const back = PlanParts.button("Restore", async () => {
          back.disabled = true;
          try { await post(`/schematics/${encodeURIComponent(p.session_id)}/restore`, {}); } catch (err) { alert(PlanChat.problem(err)); }
          drawnList = "";
          await loadPlan();
        });
        see.setAttribute("aria-label", `Open: ${p.title}`); back.setAttribute("aria-label", `Restore: ${p.title}`);
        const tools = el("div", null, "row");
        tools.append(see, back); line.lastChild.replaceChildren(tools);
        return line;
      }));
      if (!plans.length) list.append(el("p", "No archived plans.", "muted"));
      if (plans.length === LIMIT) list.append(el("p", `Only the newest ${LIMIT} are listed.`, "muted"));
    } catch (err) { list.replaceChildren(el("p", PlanChat.problem(err), "err")); }
  }

  function show(next) {
    session = next;
    rename.hidden = next.status !== "open";
    $("planArchive").textContent = next.status === "archived" ? "Restore" : "Archive";
  }
  root.PlanLibrary = { show, showArchived };
})(window);
