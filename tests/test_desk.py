"""The assistant looks into repos and allowed folders: which PC, what stays hidden, and who may read it."""
import json
import os
from pathlib import Path

import pytest
from conftest import DASH, WORKER
from repo_helpers import Runner, make_repo, register, sh, work as pc
from test_assistant import PC, ask, cloudy, cmd, last, models, work
from test_cloud_routing import env  # noqa: F401 (env is a fixture)

from coordinator import desk
from coordinator.models import DeskJob
from worker_node import desk as errands
from worker_node.config import WorkerSettings
from worker_node.desk_trees import FolderTree, check


@pytest.fixture
def notes(tmp_path):
    folder = tmp_path / "notes"
    (folder / "plans").mkdir(parents=True)
    (folder / "todo.txt").write_text("buy milk\nadd tests\n")
    (folder / "plans" / "big.md").write_text("one\n" * 5000)
    (folder / ".env").write_text("TOKEN=hunter2")
    (folder / "server.pem").write_text("hunter2")
    (folder / "my passwords.txt").write_text("hunter2")
    try:
        os.symlink("/etc/hostname", folder / "link.txt")
    except OSError:  # Windows allows links only to developers and administrators.
        pass
    return folder


@pytest.fixture
def repo(tmp_path):
    path = make_repo(tmp_path / "repos")
    (path / ".env").write_text("TOKEN=hunter2\n")
    sh(path, "add", "-A", "-f")
    sh(path, "commit", "-q", "-m", "more")
    (path / "calc.py").write_text("UNSAVED = 1\n")
    return path


def on(client, node="pc", **hardware):
    client.post("/nodes/register", headers=WORKER, json={"node_id": node, "hardware": {"repo_listing": True, "desk": 1, **hardware}})
    client.post(f"/nodes/{node}/compute", json={"enabled": True}, headers=DASH)
    client.patch(f"/nodes/{node}/roles", json={"roles": ["planner"]}, headers=DASH)


def looks(client, chat):
    return last(client, chat)["lookups"]


# --- on the coordinator -------------------------------------------------------

def test_repos_and_folders_are_listed(env, repo):  # noqa: F811
    app, client, cloud = env
    make_repo(repo.parent, "loose")
    on(client, repos=["demo", "loose"], folders=["notes"])
    register(client)
    models(client, PC)
    chat = ask(client, "What repositories do I have?")
    work(app)
    pc_runner(app, repo.parent.parent, cmd("list_repos"))
    text = looks(client, chat)[0]["text"]
    assert "- demo: branch main, on pc, private" in text and "no runs yet" in text
    assert "- loose: a git repo on pc that is not added here yet" in text and "- notes: an allowed folder on pc" in text


def pc_runner(app, tmp_path, *answers, **settings):
    """The PC does whatever waits for it, with these model answers."""
    runner = Runner(*answers)
    pc(app, tmp_path, runner, **settings)
    return runner


def test_a_pc_reads_the_commit_and_the_model_answers_from_it(env, tmp_path, repo):  # noqa: F811
    app, client, cloud = env
    on(client)
    register(client)
    models(client, PC)
    chat = ask(client, "Where is add used?")
    work(app)
    pc_runner(app, tmp_path, cmd("read_file", place="Demo", path="calc.py"))
    assert last(client, chat)["waiting"] == "Waiting for a PC to look into Demo..."
    pc_runner(app, tmp_path)  # The look itself asks no model.
    work(app)
    end = pc_runner(app, tmp_path, "It subtracts.")
    assert "return a - b" in end.prompts[0] and "UNSAVED" not in end.prompts[0]
    message = last(client, chat)
    assert message["content"] == "It subtracts." and "calc.py, lines 1 to" in message["lookups"][0]["text"]


def test_what_is_private_never_reaches_a_cloud_model(env, tmp_path, repo, notes):  # noqa: F811
    app, client, cloud = env
    on(client, folders=["notes"])
    register(client)
    cloudy(client)
    for place, path in (("demo", "calc.py"), ("notes", "todo.txt")):
        cloud.script = [cmd("read_file", place=place, path=path), "It is private."]
        chat = ask(client, "Read it")
        work(app)
        pc_runner(app, tmp_path, folders=json.dumps({"notes": str(notes)}))
        work(app)
        sent = json.dumps([json.loads(r.content) for r in cloud.requests])
        assert "return a" not in sent and "buy milk" not in sent and "only a model on the operator" in sent.lower()
        assert last(client, chat)["content"] == "It is private."  # You still see what was read.
        assert "calc.py" in looks(client, chat)[0]["text"] or "buy milk" in looks(client, chat)[0]["text"]


def test_a_repo_that_allows_it_may_be_read_by_a_cloud_model(env, tmp_path, repo):  # noqa: F811
    app, client, cloud = env
    on(client)
    register(client, allow_cloud_review=True)
    cloudy(client)
    cloud.script = [cmd("search", place="demo", text="def add"), "Found."]
    ask(client, "Where?")
    work(app)
    pc_runner(app, tmp_path)
    work(app)
    assert "calc.py:1: def add" in cloud.prompt(-1)


def test_only_the_right_and_new_enough_pc_gets_the_job(env, tmp_path, repo, notes):  # noqa: F811
    app, client, cloud = env
    on(client, "laptop", folders=["notes"])
    on(client, "old", desk=None)
    on(client, "other")
    cloudy(client)
    cloud.script = [cmd("list_folder", place="notes"), cmd("list_folder", place="nowhere"), "Done."]
    chat = ask(client, "What is in notes?")
    work(app)

    def claim(node):
        return client.post("/tasks/claim", json={"node_id": node, "repos": []}, headers=WORKER).json()
    assert claim("old")["task"] is None and claim("other")["task"] is None
    got = claim("laptop")
    assert got["desk"]["folder"] == "notes" and got["desk"]["kind"] == "list" and not got["schematic_reply"]
    body = {"node_id": "laptop", "lease_id": got["lease"]["lease_id"], "results": "todo.txt"}
    assert client.post(f"/tasks/{got['task']['task_id']}/desk", json=body, headers=WORKER).status_code == 200
    assert client.post(f"/tasks/{got['task']['task_id']}/desk", json=body, headers=WORKER).status_code == 409
    work(app)
    first, second = looks(client, chat)
    assert first["text"] == "todo.txt" and "there is no repo or allowed folder of that name" in second["text"]


def test_no_free_pc_does_not_block_the_chat(env, tmp_path, repo):  # noqa: F811
    app, client, cloud = env
    on(client)
    register(client)
    cloudy(client)
    cloud.script = [cmd("list_folder", place="demo"), "No PC."]
    chat = ask(client, "What is in demo?")
    work(app)
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE desk_jobs SET created_at = created_at - ?", (desk.WAIT_SECONDS + 1,))
    work(app)
    assert last(client, chat)["content"] == "No PC." and "no PC that has this was free" in looks(client, chat)[0]["text"]
    cloud.script = [cmd("list_folder", place="demo"), "Still none."]
    client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
    chat = ask(client, "Again?")
    work(app)
    assert "no PC with an up-to-date worker is on" in looks(client, chat)[0]["text"]


def test_a_chat_can_be_removed_while_a_pc_looks(env, repo):  # noqa: F811
    app, client, cloud = env
    on(client)
    register(client)
    cloudy(client)
    cloud.script = [cmd("list_folder", place="demo")]
    chat = ask(client, "What is in demo?")
    work(app)
    assert client.delete(f"/assistant/chats/{chat['chat_id']}", headers=DASH).status_code == 204
    with app.state.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM desk_jobs").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM tasks").fetchone()[0] == "failed"


# --- on the PC ----------------------------------------------------------------

def settings(tmp_path, notes=None, **more):
    return WorkerSettings(coordinator_url="http://x", worker_auth_token="t", node_id="pc", repos_root=tmp_path,
                          folders=json.dumps({"notes": str(notes)}) if notes else None, **more)


def test_folders_hide_secrets_links_and_hidden_files(tmp_path, notes):
    own = settings(tmp_path, notes)
    see = lambda **job: errands.do(own, DeskJob(folder="notes", **job))  # noqa: E731
    assert see(kind="list") == "plans/ (1 file)\ntodo.txt"
    assert see(kind="list", path="plans") == "big.md"
    for name in (".env", "server.pem", "my passwords.txt", "link.txt", "../repos/x", "/etc/hostname"):
        assert "There is no such file" in see(kind="read", path=name)
    assert see(kind="search", text="hunter2") == "Nothing found."
    assert see(kind="search", text="ADD") == "todo.txt:2: add tests"
    first = see(kind="read", path="./plans\\big.md")
    assert "[more: go on with from_line" in first and len(first) < 17_000
    assert "only 5000 lines" in see(kind="read", path="plans/big.md", from_line=6000)
    assert "Did you mean: plans/big.md" in see(kind="read", path="big.md")
    with pytest.raises(Exception, match="no longer allowed"):
        errands.do(own, DeskJob(folder="other", kind="list"))


def test_too_much_cannot_be_allowed(tmp_path, notes, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home" / "me")
    (tmp_path / "home" / "me" / ".ssh").mkdir(parents=True)
    check("notes", notes)
    for name, path in (("a b", notes), ("x", Path("/")), ("x", tmp_path / "home"), ("x", tmp_path / "home" / "me"),
                       ("x", tmp_path / "home" / "me" / ".ssh"), ("x", Path("notes")), ("x", notes / "todo.txt")):
        with pytest.raises(ValueError):
            check(name, path)
    with pytest.raises(ValueError):
        settings(tmp_path, tmp_path / "home")


def test_a_huge_folder_says_that_it_was_cut(notes, monkeypatch):
    monkeypatch.setattr("worker_node.desk_trees.MAX_FILES", 1)
    assert FolderTree(notes).cut


def test_a_pc_without_the_planner_role_still_looks(env, tmp_path, repo):  # noqa: F811
    app, client, cloud = env
    on(client)
    client.patch("/nodes/pc/roles", json={"roles": ["developer"]}, headers=DASH)
    register(client, allow_cloud_review=True)
    cloudy(client)
    cloud.script = [cmd("read_file", place="demo", path="calc.py"), "Read."]
    chat = ask(client, "Read it")
    work(app)
    work(app)  # Its clean-up runs again while the PC has not started.
    pc_runner(app, tmp_path)
    work(app)
    assert last(client, chat)["content"] == "Read." and "return a - b" in cloud.prompt(-1)
