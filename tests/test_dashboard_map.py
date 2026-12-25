"""The Stage map's pure parts (map-model.js, map-physics.js), run under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard"

SCRIPT = r"""
const M = require(process.argv[2]), P = require(process.argv[3]);
const assert = require("assert");
const task = (id, status, by, extra) => ({ task_id: id, status, claimed_by: by, role: "developer", stage: "RUN", payload: {}, ...extra });
const state = (tasks, items = []) => ({
  nodes: [{ node_id: "pc", online: true, compute_enabled: true, tokens_per_sec: null, approved_roles: [] },
          { node_id: "old", online: false, compute_enabled: false, approved_roles: [] }],
  run: { run_id: "r1", status: "running", stage: "RUN", tasks }, items });
const providers = [{ provider_id: "g", kind: "gemini", label: "Gemini", enabled: true },
                   { provider_id: "off", kind: "groq", label: "Groq", enabled: false }];

const idle = M.build(state([]), providers);
assert.deepStrictEqual(idle.nodes.map((n) => [n.id, n.status, n.tps]), [["pc", "idle", null], ["old", "offline", null], ["g", "idle", null]]);
const busy = M.build(state([task("a", "leased", "pc")]), providers);
assert.strictEqual(busy.nodes[0].status, "working");
assert.deepStrictEqual(busy.lamps, [2]);
assert.deepStrictEqual(M.packets(null, busy), []);
assert.deepStrictEqual(M.packets(idle, busy), [{ id: "pc", type: "receive" }]);
const done = M.build(state([task("a", "done", "pc")]), providers);
assert.deepStrictEqual(M.packets(busy, done), [{ id: "pc", type: "send" }]);
assert.deepStrictEqual(M.packets(idle, done), [{ id: "pc", type: "send" }]);   // Quicker than one poll.
assert.deepStrictEqual(M.packets(done, done), []);
// Only a cloud model bursts, and only for a completed task.
const cloudTask = (status) => M.build(state([task("c", status, "coordinator-cloud", { provider_id: "g" })]), providers);
assert.deepStrictEqual(M.packets(cloudTask("leased"), cloudTask("done")), [{ id: "g", type: "send" }, { id: "g", type: "burst" }]);
assert.deepStrictEqual(M.packets(cloudTask("leased"), cloudTask("failed")), [{ id: "g", type: "send" }]);
assert.deepStrictEqual(M.packets(cloudTask("leased"), cloudTask("queued")), [{ id: "g", type: "send" }]);
assert.strictEqual(M.callSpeed({ output_tokens: 90, duration_seconds: 3 }), 30);
assert.strictEqual(M.callSpeed({ output_tokens: 90, duration_seconds: null }), null);
const elsewhere = M.build({ ...state([]), others: [task("z", "leased", "pc")] }, providers);
assert.strictEqual(elsewhere.nodes[0].status, "working");                       // A run that is not on show.

const items = [{ trigger: "schema_needs_approval", ref: "r1" }, { trigger: "reenter_key", ref: "g" },
               { trigger: "node_offline_mid_loop", ref: "t", detail: "lease_expired on node pc" },
               { trigger: "node_offline_mid_loop", ref: "t", detail: "lease_expired on node gone" }];
const owned = M.build(state([], items), providers).items;
assert.deepStrictEqual([owned.hub.length, owned.g.length, owned.pc.length], [2, 1, 1]);

// Physics: orbs settle apart from each other, and a stretched one drifts a quarter of the way back.
const orbs = Array.from({ length: 8 }, (_, i) => P.orb("n" + i));
P.layout(orbs);
for (let i = 0; i < 600; i++) P.place(orbs, null, 1 / 30);
for (const a of orbs) for (const b of orbs) if (a !== b) assert(Math.hypot(a.x - b.x, a.y - b.y) > 60, a.id + " " + b.id);
const n = P.orb("far");
Object.assign(n, { hx: 600, hy: 0, x: 600, y: 0, length: 200, pinned: true });
P.release(n);
for (let i = 0; i < 120; i++) { P.place([n], null, 1 / 30); P.rope(n, false, false); }
assert(n.x > 460 && n.x < 530, String(n.x));
assert(n.rope.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)));
P.layout([n]);
assert(Math.abs(n.hx - 500) < 30);     // Where you left it, it stays.
"""


def test_map_model_and_physics(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = tmp_path / "map.js"
    script.write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run(["node", str(script), str(DASHBOARD / "map-model.js"), str(DASHBOARD / "map-physics.js")],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
