"""The dashboard serves a fixed list of files; the config file stays out of git."""
import importlib.util
import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("dashboard_server", ROOT / "dashboard" / "server.py")
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)


@pytest.fixture
def front():
    config = {"coordinator_url": "http://127.0.0.1:9", "auth_header": "Authorization",
              "auth_value": "Bearer SECRET-TOKEN"}
    httpd = HTTPServer(("127.0.0.1", 0), server.build_handler(
        config, b"<html></html>", server.load_assets()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.headers.get("Content-Type"), response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Content-Type"), error.read()


def test_only_the_listed_files_are_served(front):
    files = [ROOT / "dashboard" / n for n in server.ASSET_NAMES]
    files += [ROOT / "docs" / "orbital" / n for n in server.ORBITAL_NAMES]
    for path in files:
        status, kind, body = get(f"{front}/{path.name}")
        assert status == 200 and body == path.read_bytes(), path.name
        assert kind.startswith(server.KINDS[path.suffix]), path.name
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    used = re.findall(r'(?:src|href)="/([^"#]+)"', html)
    assert sorted(used) == sorted(p.name for p in files)  # Nothing missing, nothing unused.
    for path in ("/server.py", "/dashboard_config.json", "/fixtures.js", "/orbital-spec.md",
                 "/docs/orbital/orbital-geometry.js", "/dashboard_config.example.json", "/../server.py", "/approvals.js/",
                 "/approvals.js?x=1", "/%2e%2e/server.py", "/index.html", "/static/approvals.js"):
        assert get(front + path)[0] == 404, path
    assert b"SECRET-TOKEN" not in get(front + "/approvals.js")[2]


def test_config_with_the_token_is_gitignored():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "dashboard/dashboard_config.json" in lines
    if shutil.which("git"):
        ignored = subprocess.run(["git", "check-ignore", "-q", "dashboard/dashboard_config.json"],
                                 cwd=ROOT).returncode
        assert ignored == 0
        tracked = subprocess.run(["git", "ls-files", "dashboard/dashboard_config.json"], cwd=ROOT,
                                 capture_output=True, text=True).stdout.strip()
        assert tracked == ""


NODE_SCRIPT = r"""
const A = require(process.argv[2]), P = require(process.argv[3]);
const assert = require("assert");
// A fake DOM that refuses innerHTML: everything must go through textContent.
const doc = { createElement(tag) { return {
  tag, children: [], className: "", _text: "",
  set textContent(v) { this._text = String(v); }, get textContent() { return this._text; },
  set innerHTML(v) { throw new Error("innerHTML used"); },
  appendChild(c) { this.children.push(c); }, replaceChildren() { this.children = []; } }; } };
const evil = "<img src=x onerror=alert(1)>";
const item = { action_id: "a1", trigger: "schema_needs_approval", run_id: "r".repeat(12), detail: evil };
const held = { status: "pending", schema: { sub_loops: [{ sub_loop_id: "api", goal: evil, roles: ["developer"], depends_on: [] },
  { sub_loop_id: "docs", goal: "Docs", roles: ["developer", "tester"], depends_on: ["api"] }] } };
const m = A.itemModel(item, held);
assert(m.canDecide && !m.canDismiss && m.subLoops.length === 2 && m.subLoops[1].after === "api");
const done = A.itemModel(item, { status: "approved" });
assert(!done.canDecide && done.canDismiss);
const other = A.itemModel({ action_id: "b", trigger: "reenter_key", run_id: null, detail: "" }, null);
assert(!other.canDecide && other.canDismiss && other.title === "reenter_key");
const host = doc.createElement("div");
A.renderNeeds(doc, host, [m, other], { approve() {}, reject() {}, dismiss() {}, openRun() {} });
const flat = (n) => [n._text, ...n.children.flatMap(flat)];
assert(flat(host).some((t) => t.includes(evil)), "goal text kept verbatim as text");
const labels = host.children[0].children.flatMap((c) => c.children.map((b) => b._text));
assert(labels.includes("Approve") && labels.includes("Reject") && !labels.includes("Dismiss"));
const empty = doc.createElement("div");
A.renderNeeds(doc, empty, [], {});
assert(empty.children[0]._text === "Nothing needs you.");
A.renderNotes(doc, empty, { unread: 1, lines: [{ trigger: "reenter_key", run_id: null, at: 1, opened_at: 1, closed_at: null, unread: [1] }] }, { read() {}, readAll() {} });
assert(A.noteText({ trigger: "retries_exhausted", run_id: "abcdefghijkl", at: 9, opened_at: 5, closed_at: 9 }).endsWith("Closed: retries_exhausted (run abcdefgh)"));
const old = A.fromRows({ unread: 1, items: [{ kind: "action_opened", trigger: "t", created_at: 5, read_at: null, notification_id: 7 }, { kind: "action_resolved", trigger: "t", created_at: 4, read_at: 6, notification_id: 6 }] });
assert(old.lines[0].unread[0] === 7 && /Needs you/.test(A.noteText(old.lines[0])) && !old.lines[1].unread.length && /Closed/.test(A.noteText(old.lines[1])));
// presets
const prov = (id, kind, extra) => Object.assign({ provider_id: id, kind, enabled: true, allowed_roles: [], free_only: false }, extra);
let plan = P.presetPlan("local-heavy", []);
assert(plan.chain_reviews && plan.max_retries === 2 && P.ROLES.every((r) => plan.backends[r] === "ollama"));
plan = P.presetPlan("local-light", []);
assert(!plan.chain_reviews && plan.max_retries === 1);
const legacy = prov("legacy", "openrouter", { enabled: false });
const groq = prov("groq1", "groq"), free = prov("or1", "openrouter", { free_only: true });
assert(P.presetPlan("free-cloud", [legacy, groq, free]).provider_id === "or1");
assert(P.presetPlan("free-cloud", [legacy, groq]).provider_id === "groq1");
assert(P.presetPlan("free-cloud", [legacy]).error);
assert(P.presetPlan("free-cloud", [prov("c", "openai_compat")]).error);
assert(P.presetPlan("free-cloud", [prov("g", "groq", { allowed_roles: ["developer"] })]).error);
assert(P.presetPlan("nope", []).error);
console.log("OK");
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_pure_dashboard_logic_under_node(tmp_path):
    script = tmp_path / "smoke.js"
    script.write_text(NODE_SCRIPT, encoding="utf-8")
    done = subprocess.run(["node", str(script), str(ROOT / "dashboard" / "approvals.js"),
                           str(ROOT / "dashboard" / "presets.js")],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0 and "OK" in done.stdout, done.stderr
