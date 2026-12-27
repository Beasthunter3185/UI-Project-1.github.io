"""The closing report of a finished run, and a new run that corrects it."""
import json

import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, Runner, block, detail, enable, make_repo, register, repo_run, sh, work
from test_cloud_routing import env, get, provider, step  # noqa: F401 (env is a fixture)

PASS = "PROBLEMS: none\nVERDICT: PASS"


def report(client, run_id):
    found = get(client, f"/runs/{run_id}/report")
    return found and {s["title"]: "\n".join(s["lines"]) for s in found["sections"]}


def fix(client, run_id, text="It must round to two places"):
    return client.post(f"/runs/{run_id}/fix", json={"text": text}, headers=DASH)


def finish(app, client, tmp_path):
    enable(client, roles=("developer", "tester", "contrarian"))
    run_id = repo_run(client, register(client))
    for answer in (GOOD, PASS, "PROBLEMS: no docstring\nVERDICT: WARN"):
        assert report(client, run_id) is None and fix(client, run_id).status_code == 409
        work(app, tmp_path, Runner(answer))
    assert detail(client, run_id)["status"] == "completed"
    return run_id


def test_the_report_comes_from_the_records(env, tmp_path):
    app, client, _ = env
    make_repo(tmp_path / "repos")
    run_id = finish(app, client, tmp_path)
    said = report(client, run_id)
    assert said["What changed"].startswith("calc.py (+1 -1)")
    assert "pytest passed" in said["Checks"] and "tester: passed it" in said["Reviews"]
    assert "passed it with a warning" in said["Reviews"]
    assert "Nobody started the program" in said["Not tested"] and "Already failing before the work began: pytest" in said["Not tested"]
    summary = (tmp_path / "runs" / detail(client, run_id)["run_dir"] / "summary.md").read_text()
    assert "## Closing report" in summary and "calc.py" in summary


def test_a_fix_starts_from_the_finished_commit_on_the_same_pc(env, tmp_path):
    app, client, _ = env
    path = make_repo(tmp_path / "repos")
    old = finish(app, client, tmp_path)
    before = detail(client, old)
    made = fix(client, old)
    assert made.status_code == 201, made.text
    new = made.json()["run_id"]
    assert detail(client, new)["fix_of"] == old and detail(client, new)["repo_node_id"] == "pc"
    enable(client, node="other")  # It has a repo of that name too, but not the finished commit.
    held = client.post("/tasks/claim", json={"node_id": "other", "repos": ["demo"]}, headers=WORKER).json()
    assert held["task"] is None
    runner = Runner(block("calc.py", "def add(a, b):\n    return round(a + b, 2)\n"))
    work(app, tmp_path, runner)
    prompt = runner.prompts[0]
    assert "It must round to two places" in prompt and "Fix add in calc.py" in prompt and "no docstring" in prompt
    assert "return a + b" in prompt  # It starts where the finished run ended.
    task = detail(client, new)["tasks"][0]
    assert task["status"] == "done" and "round" in sh(path, "show", f"{task['work_branch']}:calc.py")
    assert detail(client, old) == before
    assert "to correct run" in json.dumps(get(client, f"/runs/{new}/story"))


def text_run(app, client, tmp_path, cloud=None, **extra):
    (tmp_path / "repos").mkdir()
    enable(client, roles=("developer", "tester", "contrarian"))
    made = client.post("/runs", json={"topic": "Write a haiku", "chain_reviews": False, **extra}, headers=DASH)
    assert made.status_code == 201, made.text
    step(app) if cloud else work(app, tmp_path, Runner("Rain on the window"))
    return made.json()["run_id"]


def test_a_text_fix_gets_the_old_answer_and_keeps_its_models(env, tmp_path):
    app, client, cloud = env
    pid = provider(client)
    old = text_run(app, client, tmp_path)
    assert detail(client, old)["status"] == "completed" and "words of text" in report(client, old)["What changed"]
    # The saved lists point to the cloud by now. Work made on the PC stays there.
    client.patch("/config", json={"role_models": {r: [{"provider_id": pid}] for r in ("developer", "tester")}}, headers=DASH)
    new = detail(client, fix(client, old, "It needs snow").json()["run_id"])
    assert [t["provider_id"] for t in new["tasks"]] == [None] and new["repo_node_id"] is None
    assert "Rain on the window" in new["tasks"][0]["payload"]["prompt"] and "It needs snow" in new["tasks"][0]["payload"]["prompt"]
    step(app)
    assert not cloud.requests


def test_a_list_goes_along(env, tmp_path):
    app, client, cloud = env
    pid = provider(client)
    old = text_run(app, client, tmp_path, cloud, role_models={"developer": [{"provider_id": pid}]})
    new = detail(client, fix(client, old).json()["run_id"])
    assert new["tasks"][0]["provider_id"] == pid


@pytest.mark.parametrize("change, words", [("removed_at = 1", "removed"), ("status = 'open'", "finished run")])
def test_what_cannot_be_fixed_says_why(env, tmp_path, change, words):
    app, client, _ = env
    old = text_run(app, client, tmp_path)
    with app.state.db.transaction() as conn:
        conn.execute(f"UPDATE runs SET {change}")
    refused = fix(client, old)
    assert refused.status_code in (404, 409) and words in refused.json()["detail"]


def test_it_needs_a_passkey():
    from signin_helpers import signin
    assert signin.needs_passkey("POST", "/runs/0123456789ab/fix", {"text": "x"})
    assert signin.needs_passkey("PATCH", "/repos/0123456789ab", {"allow_cloud_review": True})
