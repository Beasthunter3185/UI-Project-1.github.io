"""Build and Settings: what Start now sends, the three model choices, and the folded lines. Needs node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DASH
from test_cloud_routing import env, provider  # noqa: F401 (env is a fixture)

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
PC = {"provider_id": "ollama"}


def js(name, expression):
    code = f"const M = require({json.dumps(str(ROOT / 'dashboard' / name))}); console.log(JSON.stringify({expression}));"
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def row(name, kind="groq", **extra):
    return {"provider_id": name, "label": name.upper(), "kind": kind, "enabled": True, "allowed_roles": [],
            "free_only": False, "default_model": "m", **extra}


def choose(name, providers=(), saved=None, checks=(), on_pc=()):
    facts = {"saved": saved or {}, "providers": list(providers), "checks": list(checks), "keyless": ["nokey"]}
    return js("choices.js", f"M.choose({json.dumps(name)}, {json.dumps(facts)}, {json.dumps(list(on_pc))})")


def tried(name, status, model="m"):
    return {"provider_id": name, "model": model, "status": status}


def test_private_keeps_everything_on_the_pc():
    saved = {"tester": [{"provider_id": "a"}, {**PC, "model": "gemma4:12b"}]}
    found = choose("private", [row("a")], saved)
    assert found["role_models"] == {"developer": [PC], "tester": [{**PC, "model": "gemma4:12b"}], "contrarian": [PC]}
    assert found["take_turns"] == [] and found["error"] == ""


def test_mixed_and_fast_use_only_free_working_models():
    rows = [row("a"), row("b", "gemini"), row("off", enabled=False), row("nokey"), row("paid", "openrouter"), row("own", "openai_compat"),
            row("free", "openrouter", free_only=True), row("plan", allowed_roles=["planner"])]
    checks = [tried("a", "failed"), tried("free", "passed")]
    mixed = choose("mixed", rows, checks=checks)
    assert mixed["role_models"]["developer"] == [PC]
    # What passed its test goes first, what failed is left out and named, and the PC is always last.
    assert [c["provider_id"] for c in mixed["role_models"]["tester"]] == ["free", "b", "ollama"]
    assert mixed["take_turns"] == ["tester", "contrarian"] and mixed["left"] == ["A, m (failed its test)", "NOKEY (no key)"]
    fast = choose("fast", rows)
    assert [c["provider_id"] for c in fast["role_models"]["developer"]] == ["a", "b", "free", "ollama"]
    assert choose("fast", rows, on_pc=["developer"])["role_models"]["developer"] == [PC]
    assert "Settings" in choose("fast", [row("own", "openai_compat")])["error"]


def test_saved_models_are_kept_and_lists_stay_short():
    saved = {"tester": [{"provider_id": "a", "model": "big"}, {"provider_id": "a", "model": "small"}]}
    found = choose("mixed", [row(n) for n in "abcdef"], saved)["role_models"]["tester"]
    assert found[:2] == saved["tester"] and len(found) == 5 and found[-1] == PC


def test_a_repo_that_keeps_reviews_at_home():
    kept, free = {"name": "secret", "allow_cloud_review": False}, {"name": "open", "allow_cloud_review": True}
    rules = js("choices.js", f"[[], [{json.dumps(free)}], [{json.dumps(free)}, {json.dumps(kept)}]].map(M.forRepos)")
    assert [r["onlyPrivate"] for r in rules] == [False, False, True] and "secret" in rules[2]["why"]
    assert [r["onPc"] for r in rules] == [[], ["developer"], ["developer"]]


def test_what_is_said_about_a_choice():
    lists = {"tester": [{"provider_id": "a"}, {"provider_id": "b", "model": "x"}, PC], "contrarian": [{"provider_id": "a"}, PC]}
    said = js("choices.js", f"M.describe({json.dumps(lists)}, ['tester', 'contrarian'], (id) => id === 'ollama' ? 'your PC' : id)")
    assert said == ["developer: your PC", "tester: a or b (x), in turns, then your PC", "contrarian: a, then your PC"]


FORM = {"text": "Fix the header", "repo": "", "checks": [], "reviews": True, "retries": "2", "models": {}}


def request(**extra):
    return js("build.js", f"(() => {{ try {{ return M.request({json.dumps({**FORM, **extra})}); }} catch (e) {{ return e.message; }} }})()")


def test_start_now_sends_what_the_coordinator_accepts(env):  # noqa: F811
    _, client, _ = env
    a = provider(client)
    long = "Make a small page. " + "It must work on a phone. " * 20
    models = choose("mixed", [row(a)])
    for body in (request(), request(text=long, reviews=False, retries="99"),
                 request(models={k: models[k] for k in ("role_models", "take_turns")})):
        reply = client.post("/runs", json=body, headers=DASH)
        assert reply.status_code == 201, reply.text
    task = client.get("/runs", headers=DASH).json()
    run = next(r for r in task if r["topic"] == "Make a small page.")
    first = client.get(f"/runs/{run['run_id']}", headers=DASH).json()["tasks"][0]["payload"]
    assert first["prompt"] == long.strip() and first["goal"] == long.strip() and run["max_retries"] == 10
    repo = client.post("/repos", json={"name": "r", "root_path": "r"}, headers=DASH).json()["repo_id"]
    assert client.post("/runs", json=request(repo=repo, checks=["pytest"]), headers=DASH).status_code == 201
    assert "check" in request(repo=repo) and "Say what" in request(text="  ")


def test_titles_stay_short():
    words = "word " * 80
    cut = js("build.js", f"M.title({json.dumps(words)})")
    assert len(cut) <= 200 and cut.endswith("word...")
    assert js("build.js", "M.title(' two\\n lines ')") == "two lines"


def test_model_lists_name_what_is_wrong(env):  # noqa: F811
    _, client, _ = env
    a, b = provider(client), provider(client, kind="gemini")
    none = {r: [] for r in ("developer", "tester", "contrarian", "planner", "critic", "assistant", "assistant_planner")}
    problem = lambda **extra: js("model-lists.js", f"M.problem({json.dumps({**none, **extra})})")  # noqa: E731
    assert problem() == "" and "listed twice" in problem(tester=[PC, PC])
    assert "not a model id" in problem(planner=[{**PC, "model": "has space"}])
    lists = {**none, "tester": [{"provider_id": a, "model": ""}, {"provider_id": b, "model": "gemini-x"}], "contrarian": [PC]}
    body = js("model-lists.js", f"M.request({json.dumps(lists)}, ['tester', 'contrarian'])")
    assert body["take_turns"] == ["tester"]  # One model has nobody to take turns with.
    reply = client.patch("/config", json=body, headers=DASH)
    assert reply.status_code == 200 and reply.json()["settings"]["take_turns"] == ["tester"], reply.text
    assert "take_turns" not in js("model-lists.js", f"M.request({json.dumps(lists)}, null)")


def test_closed_lines_in_settings():
    rows = [row("a"), row("b"), row("c"), row("d", enabled=False)]
    said = lambda what: js("settings.js", what)  # noqa: E731
    assert said(f"M.keys({json.dumps(rows)}, {{a: {{configured: true}}, b: {{configured: false}}}})") == "1 ready, 1 without a key, 1 not checked"
    assert said("M.keys([], {})") == "none"
    assert said("M.models({})") == "none saved: your PC does everything"
    assert said("M.models({tester: [{provider_id: 'a'}], developer: [{provider_id: 'ollama'}]})") == "saved for developer, tester; cloud models for tester"
    assert said("M.github({configured: true, online: false, ready: [1]}, [{}])") == "1 repo, publisher is not running, 1 ready to publish"
    assert said("M.tools([{}], [{tools: ['x']}])") == "1 installed, 1 switched on"


def test_old_links_still_open_the_right_tab():
    shell = (ROOT / "dashboard" / "shell.js").read_text(encoding="utf-8")
    assert '{ plan: "build", deploy: "settings" }' in shell
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'id="([^"]+)"', html)
    assert len(ids) == len(set(ids)) and {"p-build", "p-settings"} <= set(ids)
    scripts = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "dashboard").glob("*.js"))
    made = set(re.findall(r'\.id = "([^"]+)"', scripts))
    missing = {i for i in re.findall(r'\$\("([A-Za-z][\w-]*)"\)', scripts) if i not in ids and i not in made}
    assert not missing, missing
