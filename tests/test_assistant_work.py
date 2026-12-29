"""The assistant works through several steps on its own, within limits, and suggests from facts."""
import json
import time

import pytest
from conftest import DASH
from test_assistant import cmd, work
from test_cloud_routing import env, get  # noqa: F401 (env is a fixture)
from test_desk import cloudy
from test_workspaces import CHECK, FIX, NEW, desk  # noqa: F401 (desk is a fixture)

from coordinator import assistant_prompt, assistant_work

PLAN = cmd("todo", points=["Read calc.py", "Correct add", "Run pytest"])
READ = cmd("read_file", place="demo", path="calc.py")


def step(desk, answer, allow=None):  # noqa: F811
    prompt = desk.model(answer).prompts[0]
    if allow:
        desk.say(allow)
    with desk.app.state.db.transaction() as conn:
        waits = conn.execute("SELECT 1 FROM desk_jobs WHERE status = 'pending'").fetchone()
    if waits:
        desk.pc()
    return prompt


def test_it_works_through_its_list_with_short_prompts(desk):  # noqa: F811
    desk.ask("Fix add")
    assert "to-do list:" not in step(desk, PLAN)
    assert "1. [ ] Read calc.py" in step(desk, READ)
    assert "return a - b" in step(desk, FIX.replace('"calc.py"}', '"calc.py", "done": 1}'), "chat")
    prompt = step(desk, READ)  # Allowed again, because the file changed.
    assert "1. [x] Read calc.py" in prompt and "This is step 4 of at most 25" in prompt
    assert "return a + b" in step(desk, CHECK.replace('"pytest"}', '"pytest", "done": 2}'), "chat")
    shown = desk.last()
    assert shown["step"] == 6 and [p["done"] for p in shown["todo"]] == [True, True, False]
    for n in range(4):
        step(desk, NEW.replace("greet.py", f"greet{n}.py"))
    prompt = desk.model("All done.").prompts[0]
    assert prompt.count("Result of") == assistant_work.RECENT and 'Earlier, {"command": "read_file"' in prompt
    assert "Fix add" in prompt and desk.last()["content"] == "All done." and desk.last()["step"] == 0


def test_three_failed_checks_end_it(desk):  # noqa: F811
    broken = FIX.replace("a + b", "a * b")
    desk.ask()
    step(desk, broken, "chat")
    step(desk, CHECK, "chat")
    step(desk, CHECK)
    step(desk, CHECK)
    assert "Stop now, because a check failed 3 times in a row" in desk.model(CHECK).prompts[0]
    assert desk.last()["status"] == "done" and "a check failed 3 times in a row" in desk.last()["content"]


def test_a_pass_and_a_made_change_start_the_count_again():
    def look(command, ok):
        return {"command": command, "ok": ok}
    failed, passed = look("run_check", False), look("run_check", True)
    assert assistant_work._failed_checks([failed, failed, look("change_file", True), failed]) == 3
    assert assistant_work._failed_checks([failed, failed, passed, failed]) == 1
    assert assistant_work._refused([look("change_file", False)] * 2 + [failed]) == 2
    assert assistant_work._refused([look("change_file", False)] * 2 + [look("write_file", True)]) == 0


def test_no_said_three_times_ends_it(desk):  # noqa: F811
    desk.ask()
    for _ in range(3):
        desk.model(FIX)
        desk.say("no")
    assert "3 changes in a row were not made" in desk.model("I leave it.").prompts[0]


def test_steps_and_time_run_out(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant_work, "STEPS", 3)
    desk.ask()
    for _ in range(3):
        assert "Stop now" not in step(desk, PLAN)
    assert "it used its 3 steps" in desk.model(PLAN).prompts[0] and "it used its 3 steps" in desk.last()["content"]
    monkeypatch.setattr(assistant_work, "STEPS", 25)
    desk.ask()
    step(desk, PLAN)
    desk.model(FIX)
    work(desk.app)
    with desk.app.state.db.transaction() as conn:  # It began 20 minutes ago and has waited 19 of them for you.
        conn.execute("UPDATE assistant_messages SET created_at = created_at - 1200 WHERE status = 'pending'")
        message = conn.execute("SELECT * FROM assistant_messages WHERE status = 'pending'").fetchone()
        conn.execute("UPDATE assistant_permits SET created_at = ?", (time.time() - 1140,))
        assert assistant_work._minutes(conn, message) == pytest.approx(1, abs=.1)
        conn.execute("UPDATE assistant_permits SET created_at = ?", (time.time() - 60,))
        assert assistant_work.limit(conn, message, []) == "it worked for 15 minutes"


def test_a_question_still_gets_six_looks(desk):  # noqa: F811
    desk.ask("What is there?")
    for name in ("pcs", "limits", "list_runs", "list_plans", "needs_you", "model_tests"):
        desk.model(cmd(name))
    assert "Do not look up anything more" in desk.model("That is all.").prompts[0]


def test_a_private_list_and_paths_never_reach_a_cloud_model(desk, env):  # noqa: F811
    desk.ask("Fix it")
    step(desk, READ)
    step(desk, cmd("todo", points=["Rename SECRET_THING"]))
    _, client, cloud = env
    cloud.script = ["I cannot see that."]
    cloudy(client)
    work(desk.app)
    prompt = cloud.prompt(-1)
    assert "SECRET_THING" not in prompt and "calc.py" not in prompt.split("Conversation:")[1] and "private repo" in prompt


def test_suggestions_come_from_facts(desk):  # noqa: F811
    found = lambda: get(desk.client, "/assistant/suggestions")  # noqa: E731
    assert found() == []
    desk.ask()
    step(desk, FIX.replace("a + b", "a * b"), "chat")
    step(desk, CHECK, "chat")
    assert found() == []  # Still at work.
    desk.model("It fails.")
    assert found() == [{"text": "1 changed file in a copy of demo where pytest fails", "ask": "", "tab": "", "chat_id": desk.chat["chat_id"]}]
    made = desk.client.post("/runs", json={"topic": "Parser <b>"}, headers=DASH).json()["run_id"]
    with desk.app.state.db.transaction() as conn:
        conn.execute("UPDATE runs SET status = 'needs_review', stage = 'BLOCKED', repo_id = (SELECT repo_id FROM repos) WHERE run_id = ?", (made,))
        conn.execute("INSERT INTO baselines VALUES (?, 'x', 'pc', '', 0, ?, ?)", (made, '[{"name": "pytest", "status": "failed", "failing": [], "summary": ""}]', time.time()))
    texts = [x["text"] for x in found()]
    assert texts[1:] == ['Why did "Parser <b>" stop?', "pytest failed in demo before the last run began. Find out why?"]
    desk.client.post("/runs/remove", json={"run_ids": [made]}, headers=DASH)
    assert len(found()) == 1


def test_long_test_output_is_shortened_and_never_ends_the_work(desk):  # noqa: F811
    """A PC's model has room for 8,000 characters. Tests on Windows wrote so much that the assistant gave up."""
    desk.ask("Fix add")
    step(desk, FIX, "chat")
    step(desk, CHECK, "chat")
    step(desk, CHECK)
    with desk.app.state.db.transaction() as conn:
        message = dict(conn.execute("SELECT * FROM assistant_messages ORDER BY message_id DESC LIMIT 1").fetchone())
        looks = json.loads(message["lookups"])
        looks[-1]["lines"][0]["text"] = "pytest: failed.\n" + "E  assert 6 == 5\n" * 400
        prompt, about = assistant_prompt.build(conn, {**message, "lookups": json.dumps(looks[:1] + looks[-1:] * 8)}, False)
    assert len(prompt) <= 8_000 and "Fix add" in prompt and "pytest: failed." in prompt and "[cut here]" in prompt and about
