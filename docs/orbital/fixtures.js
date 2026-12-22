// Invented sample state in the coordinator's response shapes. Not measurements.
(function (root) {
  const NOW = 1000;
  const node = (node_id, vram_mb, online = true, compute_enabled = true) => ({ node_id, vram_mb, online, compute_enabled });
  const task = (sub, status, o = {}) => ({ task_id: "t-" + sub, run_id: "r1", role: "developer", status, stage: "RUN", attempt: 1,
    claimed_by: null, claimed_at: null, provider_id: null, parent_task_id: null, payload: { sub_loop_id: sub, depends_on: o.deps || [] }, ...o });
  const PC = "pc-worker-1", OR = "openrouter-free";
  const base = {
    now: NOW,
    nodes: [node(PC, 12288), node("node-light", 4096)],
    providers: [{ provider_id: OR, label: OR, kind: "openrouter", enabled: true, free_only: true }],
    limits: { pools: { planner: { cap: 1, in_use: 0 }, contrarian: { cap: 2, in_use: 0 } },
      providers: [{ provider_id: OR, rpm: 20, requests_in_window: 6, cooldown_until: null, consecutive_429: 0 }] },
    actionItems: [], schema: null, tps: { [PC]: 42, [OR]: 96, "node-light": 11 },
    run: { run_id: "r1", topic: "Add a /health endpoint", stage: "RUN", status: "running", tasks: [
      task("api", "done", { claimed_by: PC, claimed_at: 900 }),
      task("auth", "leased", { claimed_by: PC, claimed_at: 960, deps: ["api"] }),
      task("docs", "leased", { provider_id: OR, claimed_by: "coordinator-cloud", claimed_at: 970, deps: ["api"] }),
      task("lint", "leased", { claimed_by: "node-light", claimed_at: 980 }),
      task("e2e", "queued", { attempt: 0, deps: ["auth", "docs"] })] },
  };
  const make = (edit) => { const s = JSON.parse(JSON.stringify(base)); edit(s); return s; };
  const cool = (s) => { s.limits.providers[0].cooldown_until = NOW + 42; s.limits.providers[0].consecutive_429 = 2; s.run.tasks[2].status = "queued"; s.tps[OR] = 0; };
  const item = (s, trigger, detail, ref = "") => s.actionItems.push({ action_id: "a" + s.actionItems.length, run_id: "r1", trigger, ref, detail, status: "open", created_at: NOW });
  const off = (s) => { s.nodes[1].online = false; s.run.tasks[3].status = "queued"; s.tps["node-light"] = 0; item(s, "node_offline_mid_loop", "node-light stopped sending heartbeats", "t-lint"); };
  const fixtures = {
    running: base,
    degraded: make((s) => { cool(s); off(s); }),
    gated: make((s) => {
      s.schema = { sub_loops: [["api", []], ["auth", ["api"]], ["docs", ["api"]], ["e2e", ["auth", "docs"]]]
        .map(([sub_loop_id, depends_on]) => ({ sub_loop_id, depends_on, goal: sub_loop_id })) };
      Object.assign(s.run, { stage: "FAN_OUT", status: "open", tasks: [] }); s.tps = {};
      item(s, "schema_needs_approval", "4 sub-loop(s) await approval", "r1"); }),
    blocked: make((s) => { Object.assign(s.run, { stage: "BLOCKED", status: "needs_review" }); s.run.tasks[1].status = "failed";
      item(s, "retries_exhausted", "auth failed 3 times", "t-auth"); }),
    idle: make((s) => { Object.assign(s.run, { stage: "REACH", status: "completed" }); s.tps = {}; s.nodes[0].compute_enabled = false;
      for (const t of s.run.tasks) { t.status = "done"; t.claimed_by = t.claimed_by || PC; t.claimed_at = t.claimed_at || 990; } }),
    unmeasured: make((s) => { s.tps = {}; }),
  };
  if (typeof module !== "undefined" && module.exports) module.exports = fixtures; else root.OrbitalFixtures = fixtures;
})(typeof window !== "undefined" ? window : globalThis);
