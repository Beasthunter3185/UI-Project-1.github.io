// Build tab, plans: keeps unsaved edits, and which plan was open, over a reload of the page. In this browser
// tab only (sessionStorage): a plan can be about a private repo, so it is gone when the tab closes.
(function (root) {
  const KEY = "acc.plan.";
  const texts = (list) => Array.isArray(list) && list.every((x) => typeof x === "string");
  const isPart = (p) => !!p && typeof p === "object" && typeof p.id === "string" && typeof p.goal === "string"
    && ["files", "invariants", "risks", "checks", "depends_on", "roles"].every((k) => texts(p[k]));

  const pack = (edit) => JSON.stringify({ base: edit.base, plan: edit.plan });
  // The kept edit, or null when it does not have the form this page works with (an older page wrote it).
  function unpack(text) {
    try {
      const { base, plan } = JSON.parse(text);
      return Number.isInteger(base) && typeof plan.summary === "string" && texts(plan.open_questions)
        && Array.isArray(plan.parts) && plan.parts.every(isPart) ? { base, dirty: true, plan, removed: [] } : null;
    } catch (e) { return null; }
  }
  const pure = { pack, unpack };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // Storage can be full or switched off; then edits just do not survive a reload.
  const write = (key, value) => { try { if (value == null) sessionStorage.removeItem(KEY + key); else sessionStorage.setItem(KEY + key, value); } catch (e) {} };
  const read = (key) => { try { return sessionStorage.getItem(KEY + key); } catch (e) { return null; } };
  root.PlanKeep = { ...pure, save: (id, edit) => write(id, pack(edit)), load: (id) => unpack(read(id)), drop: (id) => write(id, null),
    setOpen: (id) => write("open", id), open: () => read("open") };
})(typeof window !== "undefined" ? window : globalThis);
