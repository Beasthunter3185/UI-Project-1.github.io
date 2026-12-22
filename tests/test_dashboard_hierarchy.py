"""dashboard/hierarchy.js: what the form sends, and how saved lists fill it. Needs node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DASH
from test_cloud_routing import env, provider  # noqa: F401 (env is a fixture)

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def js(expression):
    code = f"const H = require({json.dumps(str(ROOT / 'dashboard' / 'hierarchy.js'))});" \
           f"console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True,
                                     check=True, timeout=30).stdout)


def firsts(developer="ollama", tester="ollama", contrarian="ollama"):
    return {"developer": {"provider_id": developer}, "tester": {"provider_id": tester},
            "contrarian": {"provider_id": contrarian}}


def plan(first, later, starts=True, supported=True):
    return js(f"H.runModels({json.dumps(first)}, {json.dumps(later)}, {json.dumps(starts)}, {json.dumps(supported)})")


def test_without_fallbacks_the_old_request_is_sent():
    local = {"preferred_backend": "ollama"}
    assert plan(firsts(tester="p1"), {}) == {"role_routing": {
        "developer": local, "tester": {"provider_id": "p1"}, "contrarian": local}}
    assert "role_models" not in plan(firsts(), {}, starts=False, supported=False)


def test_the_coordinator_accepts_what_the_form_sends(env):
    _, client, _ = env
    a, b = provider(client), provider(client, kind="gemini")
    later = {"tester": [{"provider_id": b, "model": "gemini-x"}, {"provider_id": "ollama"}]}
    sent = plan(firsts(tester=a), later)
    assert list(sent["role_models"]) == ["tester"] and "tester" not in sent["role_routing"]
    everything = plan(firsts(tester=a), later, starts=False)
    assert set(everything["role_models"]) == {"developer", "tester", "contrarian"}
    for body, starts in ((sent, True), (everything, False)):
        reply = client.post("/runs", headers=DASH, json={
            "topic": "t", "preferred_backend": "ollama", "auto_fan_out": starts, **body})
        assert reply.status_code == 201, reply.text
        assert len(reply.json()["spec"]["role_models"]["tester"]) == 3


def test_order_problems_are_named():
    assert js(f"H.orderProblem({json.dumps(firsts())}, {{}})") == ""
    twice = {"tester": [{"provider_id": "ollama"}]}
    assert "tester" in js(f"H.orderProblem({json.dumps(firsts())}, {json.dumps(twice)})")
    bad = {"developer": [{"provider_id": "p", "model": "has space"}]}
    assert "not a model id" in js(f"H.orderProblem({json.dumps(firsts())}, {json.dumps(bad)})")


def test_saved_lists_skip_disabled_providers_and_say_so():
    saved = {"developer": [{"provider_id": "off"}, {"provider_id": "on", "model": "m"}, {"provider_id": "ollama"}],
             "tester": [{"provider_id": "off"}], "planner": [{"provider_id": "on"}]}
    providers = [{"provider_id": "on", "enabled": True}, {"provider_id": "off", "enabled": False}]
    found = js(f"H.fromSaved({json.dumps(saved)}, {json.dumps(providers)})")
    assert found["first"] == {"developer": {"provider_id": "on", "model": "m"}}
    assert found["later"]["developer"] == [{"provider_id": "ollama"}]
    assert found["dropped"] == ["developer", "tester"]


def test_presets_drop_fallbacks():
    for name in ("presets.js", "deploy.js"):
        assert "clearFallbacks();" in (ROOT / "dashboard" / name).read_text(encoding="utf-8")


def test_changing_provider_resets_the_model():
    """A model id belongs to one provider; a kept one used to be sent to Ollama."""
    read = {n: (ROOT / "dashboard" / n).read_text(encoding="utf-8") for n in ("models.js", "presets.js", "deploy.js")}
    assert "sel.onchange = () => { resetModel(role); fillModelSelect(role);" in read["models.js"]
    assert "resetModel(role);" in read["presets.js"] and "ROLES.forEach(resetModel);" in read["deploy.js"]
