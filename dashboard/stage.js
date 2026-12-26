// Live Stage data: API replies -> mapper input and text. Pure; stage-view.js draws it.
(function (root) {
  // The run to show: the pinned one, else the newest unfinished one, else the newest. One without
  // activity for days (quiet) is only a last resort: all unfinished runs are listed, however old.
  // `runs` comes newest first from GET /runs.
  function chooseRun(runs, pinnedId) {
    if (pinnedId) return pinnedId;
    const found = runs.find((r) => r.status !== "completed" && !r.quiet) || runs.find((r) => !r.quiet) || runs[0];
    return found ? found.run_id : null;
  }

  // Only the server's measured rate, or null. A missing field (older coordinator) is null too.
  const rate = (row) => (typeof row.tokens_per_sec === "number" ? row.tokens_per_sec : null);

  function stageInput(state, providers, now) {
    const tps = {};
    for (const n of state.nodes) tps[n.node_id] = rate(n);
    for (const p of providers) tps[p.provider_id] = rate(p);
    return { now, run: state.run, nodes: state.nodes, providers, limits: state.limits,
             actionItems: state.items, schema: state.schema, tps };
  }

  const rateText = (tps) => (tps == null ? "tok/s n/a" : `${tps.toFixed(tps < 10 ? 1 : 0)} tok/s`);

  // Says what the time covers: Ollama reports generation time, cloud calls are timed whole.
  function usageText(u) {
    if (!u) return "no calls measured";
    const tokens = `last call ${u.output_tokens == null ? "unknown" : u.output_tokens} tokens`;
    if (u.duration_seconds == null) return `${tokens}, time not reported`;
    const kind = u.duration_source === "backend" ? "generation time"
      : u.duration_source === "wall" ? "whole request, including network" : "timing kind unknown";
    const speed = typeof u.generation_tps === "number" ? `, ${rateText(u.generation_tps)} while generating` : "";
    return `${tokens} in ${u.duration_seconds.toFixed(1)} s (${kind})${speed}`;
  }

  // Cooldown ends are on the coordinator's clock; `now` in GET /limits lines ours up with it.
  const coordinatorNow = (limits, sinceFetch, browserNow) =>
    (limits && typeof limits.now === "number" ? limits.now + sinceFetch : browserNow);

  const pure = { chooseRun, stageInput, rateText, usageText, coordinatorNow };
  if (typeof module !== "undefined" && module.exports) module.exports = pure; else root.Stage = pure;
})(typeof window !== "undefined" ? window : globalThis);
