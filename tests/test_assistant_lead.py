"""A second model thinks ahead for the assistant: when it is asked, what it may read, and that it is never needed."""
import json

import pytest
from conftest import DASH
from test_assistant import PC, cmd, models, provider, work
from test_assistant_work import READ, step
from test_cloud_routing import env  # noqa: F401 (env is a fixture)
from test_workspaces import CHECK, FIX, desk  # noqa: F401 (desk is a fixture)

from coordinator import assistant_lead

DRAFT = cmd("todo", points=["Change it", "Test it"])
PLAN = "Here it is:\n" + json.dumps({"points": ["Read calc.py", "Correct add in calc.py", "Run pytest"], "hint": "It must ADD, not subtract."})
BROKEN = FIX.replace("a + b", "a * b")


@pytest.fixture
def two(desk, env):  # noqa: F811
    """The PC does the steps, a cloud model thinks ahead. demo may be read by cloud models."""
    desk.cloud, desk.pid = env[2], provider(env[1])
    models(desk.client, {"provider_id": desk.pid}, role="assistant_planner")
    share(desk, 1)
    return desk


def share(desk, on):  # noqa: F811
    with desk.app.state.db.transaction() as conn:
        conn.execute("UPDATE repos SET allow_cloud_review = ?", (on,))


def test_it_is_asked_once_and_the_pc_follows(two):
    two.cloud.script = [PLAN]
    two.ask("Fix add in demo")
    assert "write your to-do list before anything else" in step(two, READ)
    step(two, DRAFT)
    work(two.app)
    asked = two.cloud.prompt(-1)
    assert "Fix add in demo" in asked and "1. [ ] Change it" in asked and "return a - b" in asked and '"write_file"' not in asked
    assert [p["text"] for p in two.last()["todo"]] == ["Read calc.py", "Correct add in calc.py", "Run pytest"]
    prompt = step(two, FIX, "chat")
    assert "Advice from the model that planned this:\n<<<\nIt must ADD" in prompt and "2. [ ] Correct add" in prompt
    step(two, DRAFT)  # A list written later is not planned again.
    two.model("Done.")
    look = next(x for x in two.last()["lookups"] if x["command"] == "advice")
    assert look["fields"]["why"] == "first" and len(two.cloud.requests) == 1 and two.last()["notes"] == []


def test_a_question_costs_no_plan(two):
    two.ask("What is in demo?")
    step(two, READ)
    two.model("One file.")
    assert two.last()["content"] == "One file." and not two.cloud.requests


@pytest.mark.parametrize("words, shared, reason", [("Fix SECRET in Demo", 0, "stays on your PCs"), ("Fix SECRET", 0, "names no repo")])
def test_words_about_a_private_repo_stay_on_the_pcs(two, words, shared, reason):
    share(two, shared)
    two.ask(words)
    step(two, DRAFT)
    assert "1. [ ] Change it" in two.model("Done.").prompts[0]  # It goes on with its own list.
    assert not two.cloud.requests and reason in two.last()["notes"][0] and two.last()["content"] == "Done."


def test_what_it_looked_at_counts_even_if_the_words_name_nothing(two):
    share(two, 0)
    two.ask("Fix it")
    step(two, READ)
    step(two, DRAFT)
    two.model("Done.")
    assert not two.cloud.requests and "stays on your PCs" in two.last()["notes"][0]


def test_it_helps_once_when_a_check_fails_twice(two):
    two.cloud.script = ["no plan at all", json.dumps({"points": ["Write a + b"], "hint": "You multiply."})]
    two.ask("Fix demo")
    step(two, DRAFT)  # The first plan is useless, so the PC goes on alone.
    step(two, BROKEN, "chat")
    assert "it wrote no plan" in two.last()["notes"][0]
    step(two, CHECK, "chat")
    step(two, CHECK)
    work(two.app)
    assert "the check failed twice in a row" in two.cloud.prompt(-1) and len(two.cloud.requests) == 2
    prompt = step(two, CHECK)
    assert "You multiply." in prompt and "Stop now" not in prompt
    step(two, CHECK)
    step(two, CHECK)
    assert "a check failed 3 times in a row" in two.model("I give up.").prompts[0] and len(two.cloud.requests) == 2


def test_a_limit_or_an_off_provider_does_not_hold_up_the_work(two):
    two.app.state.limits.rate_limited(two.pid, 600)
    two.ask("Fix demo")
    step(two, DRAFT)
    two.model("Done.")
    assert two.last()["content"] == "Done." and len(two.last()["notes"]) == 1 and two.last()["fallbacks"] == []


def test_a_larger_model_on_a_pc_may_plan_private_work(two):
    share(two, 0)
    models(two.client, {"provider_id": two.pid}, {**PC, "model": "large"}, role="assistant_planner")
    two.ask("Fix add in demo")
    step(two, DRAFT)
    work(two.app)
    assert two.last()["waiting"].startswith("Waiting for your PC")
    assert "You plan work" in two.model(PLAN).prompts[0]
    assert "2. [ ] Correct add in calc.py" in two.model("Done.").prompts[0]
    advice = next(x for x in two.last()["lookups"] if x["command"] == "advice")
    assert "large" in advice["fields"]["by"] and not two.cloud.requests


def test_out_of_steps_it_answers_instead_of_planning(two, monkeypatch):
    monkeypatch.setattr(assistant_lead.assistant_work, "STEPS", 1)
    two.ask("Fix demo")
    step(two, DRAFT)
    assert "it used its 1 steps" in two.model("Not done.").prompts[0] and two.last()["content"].startswith("Not done.")
    assert not two.cloud.requests


def test_its_answer_is_read_carefully():
    assert assistant_lead.read('{"command": "delete_file", "path": "x"}') is None and assistant_lead.read("[]") is None
    assert assistant_lead.read('{"points": []}') is None and assistant_lead.read('{"points": [" "]} ') is None
    found = assistant_lead.read('```json\n{"points": ["' + "a " * 300 + '"], "command": "write_file"}\n```')
    assert len(found.points[0]) <= 200 and found.hint == ""


def test_the_saved_list_is_checked_like_the_others(two):
    bad = two.client.patch("/config", json={"role_models": {"assistant_planner": [{"provider_id": "gone"}]}}, headers=DASH)
    assert bad.status_code in (404, 409, 422)


def test_what_a_chat_changed_counts_as_what_it_is_about(desk):  # noqa: F811
    """"Go on" names no repo, but the private one this chat works in must still keep a cloud model out."""
    desk.ask("Fix add in demo")
    desk.model(FIX)
    desk.say("chat")
    with desk.app.state.db.transaction() as conn:
        repo = conn.execute("SELECT repo_id FROM repos").fetchone()[0]
        message = {"repos": "[]", "lookups": "[]", "chat_id": desk.chat["chat_id"]}
        assert assistant_lead._about(conn, message, "Go on") == {repo}
        assert assistant_lead._about(conn, {**message, "chat_id": "another"}, "Go on") == set()
