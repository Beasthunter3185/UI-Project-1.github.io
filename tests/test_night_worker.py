"""The real worker with a connection that is cut: the model's answer is kept and used."""
import asyncio

import httpx
import pytest
from conftest import DASH, WORKER
from repo_helpers import GOOD, detail, enable, make_repo, register, repo_run
from test_cloud_routing import env  # noqa: F401 (a fixture)
from test_night import age, run, sql
from test_schematics import call

from coordinator.usage import Completion
from worker_node import saved_answers
from worker_node.agent import Agent
from worker_node.config import WorkerSettings
from worker_node.jobs import Jobs


class Net(httpx.ASGITransport):
    """Down while `cut`, or for good from the first path that ends with `cut_at`."""
    cut, cut_at = False, None

    async def handle_async_request(self, request):
        if self.cut_at and request.url.path.endswith(self.cut_at):
            self.cut, self.cut_at = True, None
        if self.cut:
            raise httpx.ConnectError("no network")
        return await super().handle_async_request(request)


class Slow:
    """Writes until `go` is set, and counts how often it was asked."""
    def __init__(self, text="answer"):
        self.text, self.asked, self.stopped, self.go = text, 0, 0, asyncio.Event()

    async def list_models(self):
        return ["m"]

    async def generate(self, prompt, model, check):
        self.asked += 1
        try:
            while not self.go.is_set():
                check()
                await asyncio.sleep(0.01)
        except BaseException:
            self.stopped += 1
            raise
        return Completion(self.text)

    async def aclose(self):
        pass


def night(app, tmp_path, story, text="answer"):
    async def go():
        runner = Slow(text)
        agent = Agent(WorkerSettings(
            coordinator_url="http://test", worker_auth_token="test-worker", node_id="pc", idle_poll_seconds=0.02,
            heartbeat_seconds=0.1, lease_ttl_seconds=2, output_dir=tmp_path / "out", upload_retry_seconds=0,
            repos_root=tmp_path / "repos" if (tmp_path / "repos").exists() else None, allow_checks=True), runner)
        await agent.client._http.aclose()
        net = Net(app=app)
        agent.client._http = httpx.AsyncClient(transport=net, base_url="http://test", headers=WORKER, timeout=60)
        agent._awake.set = lambda on: None
        loop = asyncio.create_task(agent.run())
        try:
            await asyncio.wait_for(story(agent, net, runner), 40)
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        return runner
    return asyncio.run(go())


async def until(check, what="it"):
    for _ in range(1500):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"never happened: {what}")


def ready(app, client, roles=("developer",)):
    enable(client, roles=roles)
    call(client, "POST", "/nodes/pc/overnight", {"hours": 8}, 200)


def status(app):
    return sql(app, "SELECT status FROM tasks")[0][0]


@pytest.mark.parametrize("back_first", [True, False])
def test_an_answer_survives_a_lost_connection(env, tmp_path, back_first):
    app, client, _ = env
    ready(app, client)
    run(client, chain_reviews=False)

    async def story(agent, net, runner):
        await until(lambda: runner.asked == 1)
        net.cut = True
        await until(lambda: not agent.jobs.lease_ids(), "the lease ends on the PC")
        assert runner.stopped == 0 and status(app) == "leased"
        if not back_first:  # The answer is complete before the network is back.
            runner.go.set()
            await until(lambda: list((tmp_path / "out" / "answers").glob("*.json")))
        age(app, 61)
        net.cut = False
        await until(lambda: sql(app, "SELECT attempt FROM tasks")[0][0] == 2, "claimed again")
        runner.go.set()
        await until(lambda: status(app) == "done")
        await until(lambda: not list((tmp_path / "out" / "answers").glob("*")), "the kept answer is dropped")

    runner = night(app, tmp_path, story)
    assert (runner.asked, runner.stopped, sql(app, "SELECT failures FROM tasks")[0][0]) == (1, 0, 0)


def test_switching_off_or_too_long_without_contact_stops_the_model(env, tmp_path, monkeypatch):
    app, client, _ = env
    monkeypatch.setattr(saved_answers, "GRACE_SECONDS", 0.5)
    ready(app, client)
    run(client, chain_reviews=False)

    async def story(agent, net, runner):
        await until(lambda: runner.asked == 1)
        net.cut = True
        await until(lambda: runner.stopped == 1, "the grace time ends")
        age(app, 61)
        net.cut = False
        await until(lambda: runner.asked == 2)
        client.post("/nodes/pc/compute", json={"enabled": False}, headers=DASH)
        await until(lambda: runner.stopped == 2, "switched off")
        await until(lambda: agent.executor.answers._writing is None, "the stopped answer is let go")

    night(app, tmp_path, story)
    assert status(app) == "queued"


@pytest.mark.parametrize("cut_at", ["/gate", "/artifacts"])
def test_a_repo_answer_is_used_again_after_its_commit(env, tmp_path, cut_at):
    app, client, _ = env
    make_repo(tmp_path / "repos")
    ready(app, client)
    run_id = repo_run(client, register(client), chain_reviews=False)

    async def story(agent, net, runner):
        net.cut_at = cut_at
        runner.go.set()
        await until(lambda: net.cut, "the cut")
        await until(lambda: not agent.jobs.lease_ids())
        age(app, 61)
        net.cut = False
        await until(lambda: status(app) == "done")

    runner = night(app, tmp_path, story, GOOD)
    row = sql(app, "SELECT * FROM tasks")[0]
    assert (runner.asked, row["attempt"], row["failures"]) == (1, 2, 0)
    assert detail(client, run_id)["stage"] == "REACH"


def test_an_answer_is_not_used_for_another_question(tmp_path):
    answers = saved_answers.Answers(Jobs(60), tmp_path)
    answers._save("t", saved_answers.key(0, "m", "p"), "text")
    assert answers._load("t", saved_answers.key(0, "m", "p")) == "text"
    assert answers._load("t", saved_answers.key(1, "m", "p")) is None  # The attempt was rejected.
    assert answers._load("other", saved_answers.key(0, "m", "p")) is None
