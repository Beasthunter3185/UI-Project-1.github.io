// What the Stage map shows, worked out from the API replies. Pure; map-view.js draws it.
(function (root) {
  const STAGES = ["FAN_OUT", "ISOLATE", "RUN", "GOVERN", "TRACE", "REACH"];
  const rate = (row) => (typeof row.tokens_per_sec === "number" ? row.tokens_per_sec : null);

  // A finished call's own average speed. Only what was measured; else null.
  function callSpeed(usage) {
    const { output_tokens: tokens, duration_seconds: seconds } = usage || {};
    return tokens > 0 && seconds > 0 ? tokens / seconds : null;
  }

  // Which orb an action item belongs to. Anything that is about a run goes to the coordinator.
  function ownerOf(item) {
    if (item.trigger === "reenter_key") return item.ref || "hub";
    if (item.trigger === "node_offline_mid_loop") {
      const found = /on node (\S+)$/.exec(item.detail || "");
      return found ? found[1] : "hub";
    }
    return "hub";
  }

  function statusOf(node, tasks) {
    if (node.kind === "pc" && !node.online) return "offline";
    if (node.kind === "pc" && !node.computeOn) return "compute off";
    return tasks.length ? "working" : "idle";
  }

  function build(state, providers) {
    const all = [...((state.run && state.run.tasks) || []), ...(state.others || [])];
    const leased = all.filter((t) => t.status === "leased");
    const rows = [
      ...state.nodes.map((n) => ({ id: n.node_id, label: n.node_id, kind: "pc", online: !!n.online,
        computeOn: !!n.compute_enabled, source: n, roles: n.approved_roles || [] })),
      ...providers.filter((p) => p.enabled).map((p) => ({ id: p.provider_id, label: p.label || p.kind,
        kind: "cloud", online: true, computeOn: true, source: p, roles: p.allowed_roles || [] })),
    ];
    const items = { hub: [] };
    for (const item of state.items || []) {
      const owner = ownerOf(item);
      const key = rows.some((r) => r.id === owner) ? owner : "hub";
      (items[key] = items[key] || []).push(item);
    }
    const nodes = rows.map((r) => {
      const tasks = leased.filter((t) => (t.provider_id || t.claimed_by) === r.id).map((t) => ({
        id: t.task_id, role: t.role || "task", loop: (t.payload && t.payload.sub_loop_id) || null,
        stage: t.stage, claimedAt: t.claimed_at }));
      return { ...r, tasks, status: statusOf(r, tasks), tps: rate(r.source), live: r.source.live || null,
        average: callSpeed(r.source.last_usage) };
    });
    // Up to three lamps: the stages of the tasks running now, else the run's own stage.
    let lamps = [...new Set(leased.map((t) => STAGES.indexOf(t.stage)).filter((i) => i >= 0))].slice(0, 3);
    if (!lamps.length && state.run && state.run.status === "running" && STAGES.includes(state.run.stage)) {
      lamps = [STAGES.indexOf(state.run.stage)];
    }
    // Finished tasks and who ran them, so a task quicker than one poll still sends its packet.
    const ended = (...states) => new Map(all.filter((t) => states.includes(t.status))
      .map((t) => [t.task_id, t.provider_id || t.claimed_by]));
    return { runId: state.run ? state.run.run_id : null, nodes, items, lamps,
      done: ended("done", "failed"),
      finished: new Map([...ended("done")].filter(([id]) => !all.some((t) => t.task_id === id && t.verdict === "BLOCK"))) };
  }

  // What changed between two polls: a task picked up is a packet in, a task let go is a packet out.
  function packets(before, after) {
    if (!before || before.runId !== after.runId) return [];
    const held = new Map(before.nodes.map((n) => [n.id, new Set(n.tasks.map((t) => t.id))]));
    const out = [];
    for (const n of after.nodes) {
      const had = held.get(n.id);
      if (!had) continue;
      const has = new Set(n.tasks.map((t) => t.id));
      const quick = [...after.done].some(([id, owner]) => owner === n.id && !before.done.has(id) && !had.has(id));
      if (quick || [...had].some((id) => !has.has(id))) out.push({ id: n.id, type: "send" });
      // Only a cloud model's completed task ends in a burst, never a released or failed one,
      // nor a blocked review that the operator accepted later.
      if (n.kind === "cloud" && [...after.finished].some(([id, owner]) => owner === n.id && !before.finished.has(id))) out.push({ id: n.id, type: "burst" });
      if ([...has].some((id) => !had.has(id))) out.push({ id: n.id, type: "receive" });
    }
    return out;
  }

  const api = { callSpeed, build, packets, ownerOf, STAGES };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.MapModel = api;
})(typeof window !== "undefined" ? window : globalThis);
