"""The assistant changes files: only after a yes, only in a copy, and the owner decides what stays."""
import asyncio
import json
import time

import pytest
from conftest import DASH
from repo_helpers import make_repo, register, sh, worktree_leftovers
from test_assistant import PC, ask, cmd, last, models, work
from test_cloud_routing import env, get  # noqa: F401 (env is a fixture)
from test_desk import on, pc_runner

from coordinator import assistant, assistant_commands, permits, workspaces
from coordinator.assistant_commands import Malformed, find
from coordinator.requests import DeskJob
from worker_node import workspace as steps
from worker_node.config import WorkerSettings

NEW = cmd("write_file", place="demo", path="src/greet.py") + "\n```python\ndef greet():\n    return \"hi\"\n```"
FIX = cmd("change_file", place="demo", path="calc.py") + "\n```\n<<<<<<< OLD\n    return a - b\n=======\n    return a + b\n>>>>>>> NEW\n```"
CHECK = cmd("run_check", place="demo", check="pytest")


@pytest.fixture
def desk(env, tmp_path):  # noqa: F811
    app, client, _ = env
    make_repo(tmp_path / "repos")
    on(client, desk=2, repos=["demo"])
    register(client)
    models(client, PC)

    class Desk:
        repo = tmp_path / "repos" / "demo"
        leftovers = staticmethod(lambda: worktree_leftovers(tmp_path))

        def __init__(self):
            self.app, self.client, self.chat = app, client, None

        def ask(self, text="Do it"):
            self.chat = ask(client, text, self.chat and self.chat["chat_id"])

        def model(self, answer):
            work(app)
            return pc_runner(app, tmp_path, answer)

        def pc(self, **settings):
            work(app)
            pc_runner(app, tmp_path, **settings)
            work(app)

        def permits(self):
            return get(client, "/assistant/permits")

        def say(self, answer, code=200):
            work(app)
            reply = client.post(f"/assistant/permits/{self.permits()[0]['permit_id']}", json={"answer": answer}, headers=DASH)
            assert reply.status_code == code, reply.text

        def spaces(self):
            return get(client, f"/assistant/chats/{self.chat['chat_id']}/workspaces")

        def press(self, what, code=200, **body):
            space = self.spaces()[-1]
            reply = client.post(f"/assistant/workspaces/{space['workspace_id']}/{what}", json=body or None, headers=DASH)
            assert reply.status_code == code, reply.text
            return reply.json()

        def last(self):
            return last(client, self.chat)
    return Desk()


def test_a_file_in_a_block_behind_the_command_is_found():
    assert find("I will write it.\n" + NEW) == ("I will write it.", "write_file", {"place": "demo", "path": "src/greet.py", "text": 'def greet():\n    return "hi"\n'})
    assert find(FIX)[2] == {"place": "demo", "path": "calc.py", "old": "    return a - b\n", "new": "    return a + b\n"}
    inner = cmd("write_file", place="demo", path="README.md") + '\n```md\nUse it:\n```sh\nrun\n```\n{"command": "pcs"}\n```\n'
    assert find(inner)[2]["text"] == 'Use it:\n```sh\nrun\n```\n{"command": "pcs"}\n'
    assert find('```json\n' + cmd("write_file", place="demo", path="a.txt") + '\n```\n\n```\nhello\n```')[2]["text"].endswith("hello\n")
    assert find('{"command": "write_file", "place": "demo", "path": "a", "text": "one\ntwo"}')[2]["text"] == "one\ntwo"
    for cut in (NEW[:-4], cmd("write_file", place="demo", path="a"), cmd("change_file", place="demo", path="a") + "\n```\nx\n```"):
        with pytest.raises(Malformed):
            find(cut)


def test_it_asks_once_changes_a_copy_and_the_owner_keeps_it(desk):
    before = sh(desk.repo, "rev-parse", "HEAD")
    desk.ask("Fix add")
    desk.model(FIX)
    work(desk.app)
    permit = desk.permits()[0]
    assert permit["title"] == "May the assistant change calc.py?" and "PC: pc" in permit["lines"]
    assert "return a - b" in permit["text"] and desk.last()["waiting"] == "Waiting for your permission..."
    desk.pc()  # Nothing happens without an answer.
    assert desk.spaces() == [] and "wip/" not in sh(desk.repo, "branch", "-a")
    desk.say("chat")
    assert desk.last()["waiting"] == "Waiting for pc to go on in demo..."
    desk.pc()
    desk.model(NEW)  # The same kind in the same chat: no new question.
    assert desk.permits() == []
    desk.pc()
    desk.model(CHECK)  # Running code is another kind.
    assert "Windows account" in " ".join(desk.permits()[0]["lines"])
    desk.say("once")
    desk.pc()
    desk.model(cmd("read_file", place="demo", path="calc.py"))
    desk.pc()  # It sees its own copy.
    prompt = desk.model("I corrected add.").prompts[0]
    assert "return a + b" in prompt and "pytest: passed" in prompt and "<<<<<<< OLD" not in prompt.split("Conversation:")[1]
    space = desk.spaces()[0]
    assert [f["path"] for f in space["files"]] == ["calc.py", "src/greet.py"] and "+    return a + b" in space["diff"]
    assert space["checks"] == {"pytest": {"status": "passed", "current": True}} and space["tests_changed"] == []
    assert sh(desk.repo, "rev-parse", "HEAD") == before and "a - b" in (desk.repo / "calc.py").read_text() and not desk.leftovers()

    (desk.repo / "mine.txt").write_text("my own work")
    desk.press("keep", 409, head_sha=before)  # Not what was seen.
    assert desk.press("keep", head_sha=space["head_sha"])["status"] == "keeping"
    desk.pc()
    kept = desk.spaces()[0]
    assert kept["status"] == "kept" and kept["diff"] == "" and "a + b" in (desk.repo / "calc.py").read_text()
    assert (desk.repo / "mine.txt").read_text() == "my own work" and "wip/" not in sh(desk.repo, "branch", "-a")
    assert sh(desk.repo, "log", "-1", "--format=%s") == "Assistant: Fix add"
    log = [e["what"] for e in kept["log"]]
    assert log[0] == "Asked: change calc.py" and "You allowed it for this chat (change)" in log and log[-1] == "Kept: merged into your folder on pc"
    desk.press("drop", 409)


def test_no_means_no_and_silence_too(desk, monkeypatch):
    desk.ask()
    desk.model(FIX)
    desk.say("no")
    with desk.app.state.db.transaction() as conn:  # What it is about stays marked: a cloud model never sees it.
        look = json.loads(conn.execute("SELECT lookups FROM assistant_messages ORDER BY message_id DESC LIMIT 1").fetchone()[0])[0]
        assert look["about"] and look["lines"][0]["repo"] == look["about"]
    assert "did not allow this" in desk.model(FIX).prompts[0]
    work(desk.app)
    monkeypatch.setattr(permits, "EXPIRE_SECONDS", 0)
    work(desk.app)
    monkeypatch.setattr(permits, "EXPIRE_SECONDS", 600)
    assert "did not answer within 10 minutes" in desk.model("I wanted to fix add.").prompts[0]
    assert desk.spaces() == [] and "wip/" not in sh(desk.repo, "branch", "-a")
    with desk.app.state.db.transaction() as conn:
        assert [r[0] for r in conn.execute("SELECT answer FROM assistant_permits ORDER BY created_at")] == ["no", "expired"]


def changed(desk, answer=FIX):
    desk.ask()
    desk.model(answer)
    desk.say("chat")
    desk.pc()
    desk.model("Done.")
    return desk.spaces()[0]


def test_nothing_of_the_owners_is_ever_overwritten(desk):
    space = changed(desk)
    (desk.repo / "calc.py").write_text("MINE = 1\n")
    desk.press("keep", head_sha=space["head_sha"])
    desk.pc()
    space = desk.spaces()[0]
    assert space["status"] == "open" and "is in the way" in space["reason"] and (desk.repo / "calc.py").read_text() == "MINE = 1\n"
    sh(desk.repo, "commit", "-qam", "mine")
    desk.press("keep", head_sha=space["head_sha"])
    desk.pc()
    assert "do not fit together" in desk.spaces()[0]["reason"] and sh(desk.repo, "status", "--porcelain") == ""
    sh(desk.repo, "checkout", "-q", "-b", "other")
    desk.press("keep", head_sha=space["head_sha"])
    desk.pc()
    assert "on the branch other" in desk.spaces()[0]["reason"]


def test_throwing_away_and_deleting_the_chat(desk):
    changed(desk)
    chat = f"/assistant/chats/{desk.chat['chat_id']}"
    assert desk.client.delete(chat, headers=DASH).status_code == 409  # Not decided yet.
    desk.press("drop")
    desk.pc()
    assert desk.spaces()[0]["status"] == "dropped" and "wip/" not in sh(desk.repo, "branch", "-a")
    assert "a - b" in (desk.repo / "calc.py").read_text()
    assert desk.client.delete(chat, headers=DASH).status_code == 204
    with desk.app.state.db.transaction() as conn:  # What was asked and allowed stays.
        assert conn.execute("SELECT COUNT(*) FROM assistant_log").fetchone()[0] >= 4
        for change in ("UPDATE assistant_log SET what = ''", "DELETE FROM assistant_log", "DELETE FROM assistant_permits", "UPDATE assistant_permits SET answer = 'no'"):
            with pytest.raises(Exception, match="append-only|never changed"):
                conn.execute(change)


def test_a_pc_that_is_off_cannot_keep_but_you_can_let_go(desk):
    space = changed(desk)
    desk.client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    desk.press("keep", 409, head_sha=space["head_sha"])
    assert "still there" in desk.press("drop")["reason"]


@pytest.mark.parametrize("answer, words", [
    (cmd("write_file", place="demo", path="../out.txt") + "\n```\nx\n```", "not a usable path"),
    (cmd("write_file", place="demo", path=".git/config") + "\n```\nx\n```", "not a usable path"),
    (cmd("write_file", place="demo", path=".env") + "\n```\nx\n```", "holds secrets"),
    (cmd("write_file", place="demo", path=".github/workflows/x.yml") + "\n```\nx\n```", "GitHub runs"),
    (cmd("write_file", place="demo", path="calc.py") + "\n```\nx\n```", "exists already"),
    (cmd("rename_file", place="demo", path="calc.py", to="../calc.py"), "not a usable path"),
    (cmd("rename_file", place="demo", path="calc.py", to="tests/test_calc.py"), "exists already"),
    (cmd("delete_file", place="demo", path="nope.py"), "there is no file"),
    (FIX.replace("a - b", "a / b"), "is not in calc.py"), (FIX.replace("    return a - b\n", "\n"), "2 times in calc.py")])
def test_what_the_pc_refuses(desk, answer, words):
    desk.ask()
    desk.model(answer)
    desk.say("once")
    desk.pc()
    assert words in desk.model("I could not.").prompts[0] and desk.spaces() == []
    assert sh(desk.repo, "status", "--porcelain") == "" and not (desk.repo.parent / "out.txt").exists()


def test_delete_rename_and_changed_tests_are_shown(desk):
    space = changed(desk, cmd("delete_file", place="demo", path="tests/test_calc.py"))
    assert space["tests_changed"] == ["tests/test_calc.py"] and space["files"][0]["removed_file"]
    desk.ask("And now?")
    desk.model(cmd("rename_file", place="demo", path="calc.py", to="lib/calc.py"))
    desk.pc()
    desk.model("Renamed.")
    assert [f["path"] for f in desk.spaces()[0]["files"]] == ["calc.py", "lib/calc.py", "tests/test_calc.py"]


def test_checks_stay_off_where_the_pc_does_not_allow_them(desk):
    settings = WorkerSettings(coordinator_url="http://x", worker_auth_token="t", node_id="pc", repos_root=desk.repo.parent, allow_checks=False)
    job = DeskJob(kind="check", repo="demo", ref="main", branch="wip/0123456789abcdef/assistant", check="pytest")
    text, state = asyncio.run(steps.do(settings, job))
    assert "may not run checks" in text and state is None and "wip/" not in sh(desk.repo, "branch", "-a")
    for branch in ("main", "wip/other/assistant", None):  # Whatever a coordinator says, only branches of this kind are touched.
        text, state = asyncio.run(steps.do(settings, job.model_copy(update={"kind": "drop", "branch": branch})))
        assert "not on this PC" in text and state is None


def test_folders_and_old_workers_cannot_be_changed(desk):
    desk.ask()
    desk.model(cmd("write_file", place="notes", path="a.txt") + "\n```\nx\n```")
    assert "only in a repo" in desk.model("No.").prompts[0]
    on(desk.client, desk=1, repos=["demo"])
    desk.ask()
    prompt = desk.model(FIX).prompts[0]
    assert "change_file" not in prompt.split("Conversation:")[0]
    assert "can change files; it may need an update" in desk.model("No.").prompts[0] and desk.permits() == []


def test_stop_ends_the_question_and_the_work(desk):
    desk.ask()
    desk.model(FIX)
    work(desk.app)
    desk.client.post(f"/assistant/chats/{desk.chat['chat_id']}/stop", headers=DASH)
    assert desk.permits() == [] and desk.last()["content"] == "Stopped."
    desk.ask()
    desk.model(FIX)
    desk.say("chat")
    desk.client.post(f"/assistant/chats/{desk.chat['chat_id']}/stop", headers=DASH)
    desk.pc()
    assert desk.last()["status"] == "done" and desk.spaces() == []


def test_a_restart_keeps_the_question_open(desk):
    desk.ask()
    desk.model(FIX)
    work(desk.app)
    with desk.app.state.db.transaction() as conn:
        assistant.fail_interrupted(conn)
    desk.say("once")
    desk.pc()
    assert len(desk.spaces()) == 1


def test_an_answer_too_late_does_nothing(desk, monkeypatch):
    desk.ask()
    desk.model(FIX)
    work(desk.app)
    permit = desk.permits()[0]["permit_id"]
    now = time.time()
    monkeypatch.setattr(permits.time, "time", lambda: now + 601)
    assert desk.client.post(f"/assistant/permits/{permit}", json={"answer": "chat"}, headers=DASH).status_code == 409


def test_allowing_and_keeping_need_a_passkey_and_no_does_not():
    from test_signin import signin
    ask_, keep = "/assistant/permits/ab12", "/assistant/workspaces/ab12/keep"
    assert signin.needs_passkey("POST", ask_, {"answer": "once"}) and signin.needs_passkey("POST", ask_, {"answer": "chat"})
    assert signin.needs_passkey("POST", ask_, {"answer": "no", "x": 1}) and signin.needs_passkey("POST", ask_, None)
    assert signin.needs_passkey("POST", keep, {"head_sha": "0" * 40})
    assert not signin.needs_passkey("POST", ask_, {"answer": "no"})
    assert not signin.needs_passkey("POST", "/assistant/workspaces/ab12/drop", None)


def test_the_model_has_no_command_for_the_owners_buttons():
    assert not {n for n in assistant_commands.ALL if any(w in n for w in ("keep", "merge", "allow", "permit", "drop", "accept", "approve", "publish"))}
    assert workspaces.CLOSED == ("kept", "dropped")
    assert json.dumps(permits.short("write_file", {"place": "x", "path": "y", "text": "secret"})) == '{"place": "x", "path": "y"}'


def test_a_check_of_the_project_itself_is_asked_for_only_if_the_pc_has_it(desk):
    own = cmd("run_check", place="demo", check="project:test")
    desk.ask()
    desk.model(own)
    assert desk.permits() == [] and "has no check project:test" in str(desk.last())
    on(desk.client, desk=2, repos=["demo"], projects={"demo": {"checks": ["test"], "apart": True}})
    desk.model(CHECK)
    assert desk.permits() == [] and "use project:test" in str(desk.last())
    desk.model(own)
    assert "separate Linux box" in " ".join(desk.permits()[0]["lines"])


def one_change(desk):
    """One change in the copy, waiting for the operator."""
    desk.ask("Fix add")
    desk.model(FIX)
    desk.say("chat")
    desk.pc()
    desk.model("Done.")
    return desk.spaces()[0]


def test_keep_waits_for_the_assistant_and_for_the_pc(desk):
    space = one_change(desk)
    desk.ask("And now more")
    assert "still at work" in desk.press("keep", 409, head_sha=space["head_sha"])["detail"]
    desk.model("No more to do.")
    desk.client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    assert "is off" in desk.press("keep", 409, head_sha=space["head_sha"])["detail"]
    assert "a - b" in (desk.repo / "calc.py").read_text() and desk.spaces()[0]["status"] == "open"


def test_changes_are_not_begun_again_on_another_pc(desk):
    one_change(desk)
    desk.client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    on(desk.client, "other", desk=2, repos=["demo"])
    with desk.app.state.db.transaction() as conn, pytest.raises(workspaces.NothingThere, match="the changes are on pc, which is off"):
        workspaces.find(conn, desk.app, desk.chat["chat_id"], "demo")


def test_an_unknown_question_cannot_be_answered(desk):
    assert desk.client.post("/assistant/permits/nothing/", json={"answer": "once"}, headers=DASH, follow_redirects=True).status_code == 404
    assert desk.client.post("/assistant/permits/nothing", json={"answer": "once"}, headers=DASH).status_code == 404


def test_stopping_one_chat_leaves_the_question_of_another_open(desk):
    desk.ask("Fix add")
    desk.model(FIX)
    first, desk.chat = desk.chat, None
    desk.ask("Fix it here too")
    desk.model(FIX)
    assert len(desk.permits()) == 2
    second = desk.chat["chat_id"]
    with desk.app.state.db.transaction() as conn:
        mine = conn.execute("SELECT MAX(message_id) FROM assistant_messages WHERE chat_id = ?", (second,)).fetchone()[0]
        permits.withdraw(conn, mine)
        left = [r[0] for r in conn.execute("SELECT m.chat_id FROM assistant_permits p JOIN assistant_messages m USING (message_id) WHERE p.answer IS NULL")]
    assert left == [first["chat_id"]]


def test_keep_leaves_a_half_finished_merge_of_yours_alone(desk):
    space = one_change(desk)
    sh(desk.repo, "checkout", "-q", "-b", "mine")
    (desk.repo / "mine.txt").write_text("mine")
    sh(desk.repo, "add", "mine.txt")
    sh(desk.repo, "commit", "-q", "-m", "mine")
    sh(desk.repo, "checkout", "-q", "main")
    sh(desk.repo, "merge", "--no-ff", "--no-commit", "mine")
    before = sh(desk.repo, "rev-parse", "HEAD")
    desk.press("keep", head_sha=space["head_sha"])
    desk.pc()
    now = desk.spaces()[0]
    assert now["status"] == "open" and "middle of a merge" in now["reason"]
    assert sh(desk.repo, "rev-parse", "HEAD") == before and sh(desk.repo, "rev-parse", "MERGE_HEAD") and (desk.repo / "mine.txt").exists()


def test_keep_takes_only_the_commit_that_was_shown(desk):
    space = one_change(desk)
    before = sh(desk.repo, "rev-parse", "HEAD")
    desk.press("keep", head_sha=space["head_sha"])
    sh(desk.repo, "update-ref", f"refs/heads/{space['branch']}", before)  # Something moved it on the PC after the click.
    desk.pc()
    now = desk.spaces()[0]
    assert now["status"] == "open" and "not those you saw" in now["reason"] and sh(desk.repo, "rev-parse", "HEAD") == before


def test_two_chats_and_two_repos_have_copies_of_their_own(desk):
    from coordinator import workspaces
    space = one_change(desk)
    repo_id = get(desk.client, "/repos")[0]["repo_id"]
    with desk.app.state.db.transaction() as conn:
        assert workspaces.current(conn, desk.chat["chat_id"], repo_id)["workspace_id"] == space["workspace_id"]
        assert workspaces.current(conn, "another chat", repo_id) is None and workspaces.current(conn, desk.chat["chat_id"], "another repo") is None


def test_a_yes_after_the_copy_was_closed_changes_nothing(desk):
    desk.ask("Fix add")
    desk.model(FIX)
    work(desk.app)
    question = desk.permits()[0]["permit_id"]
    with desk.app.state.db.transaction() as conn:
        conn.execute("UPDATE assistant_workspaces SET status = 'dropped'")
        _, look = permits.answer(conn, question, "once")
        assert look and "closed in the meantime" in str(look)
        assert conn.execute("SELECT COUNT(*) FROM desk_jobs WHERE status = 'pending'").fetchone()[0] == 0
