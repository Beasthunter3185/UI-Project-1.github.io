// Groups a run's tasks into parts (sub-loops) for the DAG & Loops tree. Pure; timeline.js draws it.
(function (root) {
  const ORDER = { developer: 0, tester: 1, contrarian: 2 };

  // A review belongs to the part of the work it reviews.
  function partOf(task, byId) {
    const own = task.payload && task.payload.sub_loop_id;
    if (own) return own;
    const parent = task.parent_task_id && byId.get(task.parent_task_id);
    return parent ? partOf(parent, byId) : "main";
  }

  function stateOf(tasks, waitsFor) {
    if (tasks.some((t) => t.status === "failed")) return "blocked";
    if (tasks.every((t) => t.status === "done")) return "done";
    const busy = tasks.find((t) => t.status === "leased");
    if (busy) return `${busy.role || "task"} working`;
    if (waitsFor.length) return `waiting for ${waitsFor.join(", ")}`;
    return "queued";
  }

  // [{ id, deps, depth, state, tasks }]: each part comes after the parts it waits for.
  function build(tasks) {
    const byId = new Map(tasks.map((t) => [t.task_id, t])), parts = new Map();
    for (const t of [...tasks].sort((a, b) => a.created_at - b.created_at || (ORDER[a.role] ?? 9) - (ORDER[b.role] ?? 9))) {
      const id = partOf(t, byId);
      if (!parts.has(id)) parts.set(id, { id, deps: [], tasks: [] });
      const part = parts.get(id);
      part.tasks.push(t);
      for (const d of (t.payload && t.payload.depends_on) || []) if (!part.deps.includes(d)) part.deps.push(d);
    }
    const out = [], placed = new Map();
    function place(part, seen) {
      if (placed.has(part.id)) return placed.get(part.id);
      seen.add(part.id);
      let depth = 0;
      for (const d of part.deps) {
        const before = parts.get(d);
        if (before && !(seen.has(d) && !placed.has(d))) depth = Math.max(depth, place(before, seen) + 1);
      }
      const open = part.deps.filter((d) => parts.has(d) && !parts.get(d).tasks.every((t) => t.status === "done"));
      placed.set(part.id, depth);
      out.push({ ...part, depth, state: stateOf(part.tasks, open) });
      return depth;
    }
    for (const part of parts.values()) place(part, new Set());
    return out;
  }

  const api = { partOf, build };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Parts = api;
})(typeof window !== "undefined" ? window : globalThis);
