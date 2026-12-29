"""Thinking levels, the router's rules, and several models one after another on one PC."""
import asyncio
import json

import httpx
import pytest
from repo_helpers import BAD, GOOD, Runner, block, detail, enable, make_repo, register, repo_run, sh, work
from test_swarm_loop import add_task
from test_swarm_loop import enable as enable_pc

from coordinator.usage import Completion
from worker_node import crew, crew_check, router, thinking
from worker_node.config import WorkerSettings
from worker_node.runner import OllamaRunner, RunnerError
from worker_node.thinking import Abilities, Effort, Level, Skill

GRADED = Abilities(capabilities=["completion", "vision", "thinking"], values=["low", "medium", "high", "xhigh"])


class Models:
    """Pretend models. says: {model: answer, or a list of answers in turn, or an exception}."""

    def __init__(self, abilities=GRADED, missing=(), **says):
        self.says = {k.replace("_", ":"): v for k, v in says.items()}
        self.able, self.missing, self.calls, self.log = abilities, missing, [], []

    async def list_models(self):
        return [m for m in ("small:1", "eyes:1", "planner:1", "coder:1", "judge:1", "talker:1", "llama3.2:latest")
                if m not in self.missing]

    async def abilities(self, model):
        return self.able

    async def unload(self, model):
        self.log.append(f"-{model}")

    async def generate(self, prompt, model, check, **options):
        check()
        self.calls.append((model, prompt, options))
        self.log.append(model)
        said = self.says[model]
        said = said.pop(0) if isinstance(said, list) else said
        if isinstance(said, BaseException):
            raise said
        return said if isinstance(said, Completion) else Completion(said)


ALL = {"router": "small:1", "models": {"see": "eyes:1", "plan": "planner:1", "code": "coder:1",
                                       "review": "judge:1", "chat": "talker:1"}}


@pytest.fixture(autouse=True)
def repos_root(tmp_path):
    (tmp_path / "repos").mkdir()


def file(tmp_path, content=ALL):
    path = tmp_path / "crew.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def result(tmp_path, task_id):
    return json.loads((tmp_path / "output-pc" / f"{task_id}.json").read_text(encoding="utf-8"))


# --- thinking.py ---
def test_the_level_follows_the_work_and_its_history():
    assert thinking.decide(Skill.CODE, Effort.EASY) == Level.LOW
    assert thinking.decide(Skill.CODE, Effort.NORMAL, failures=1) == Level.HIGH
    assert thinking.decide(Skill.CODE, Effort.HARD, failures=5) == Level.MAX
    assert thinking.decide(Skill.CODE, Effort.HARD, failures=2, cut_off=True) == Level.MEDIUM
    assert thinking.decide(Skill.CHAT, Effort.EASY, cut_off=True) == Level.OFF
    assert thinking.decide(Skill.SEE, Effort.HARD, failures=3) == Level.OFF


@pytest.mark.parametrize("values, sent", [
    (["low", "medium", "high"], ["low", "low", "medium", "high", "high"]),
    (["xhigh", "high", "low", "off"], ["off", "low", "low", "high", "xhigh"]),
    ([False, "low", "high", "max"], [False, "low", "low", "high", "max"]),
    ([True, False], [False, True, True, True, True]),
    ([False], [None] * 5), ([True], [None] * 5), ([], [None] * 5), (["strange"], [None] * 5)])
def test_only_values_the_model_has_are_sent(values, sent):
    found = [thinking.for_ollama(level, Abilities(values=values)) for level in Level]
    assert found == sent and [type(f) for f in found] == [type(s) for s in sent]


def test_without_a_list_only_on_and_off_are_sent():
    assert thinking.for_ollama(Level.HIGH, Abilities(capabilities=["thinking"])) is True
    assert thinking.for_ollama(Level.OFF, Abilities(capabilities=["thinking"])) is False
    assert thinking.for_ollama(Level.HIGH, Abilities(capabilities=["completion"])) is None


# --- router.py ---
def test_rules_decide_what_they_can():
    rules = router.by_rules
    assert rules("x", review=True, material=30_000) == router.Route(skill="review", effort="hard")
    assert rules("Fix it", repo=True, files=1) == router.Route(skill="code", effort="easy")
    assert rules("Fix it", repo=True, files=5).effort == rules("Fix it", repo=True, failures=1).effort == "hard"
    assert rules("Fix it", repo=True, files=3).effort == "normal" and rules("Fix it", repo=True).open and rules("Correct calc.py").skill == "code"
    assert rules("Write a poem about rain") == router.Route()


@pytest.mark.parametrize("answer", ["", "code", "[]", '{"skill": "rm -rf", "effort": "hard"}', '{"skill": "code"}'])
def test_an_unreadable_router_answer_means_normal(answer):
    assert router.settle(router.Route(), answer) == router.Route(skill="chat", effort="normal")


def test_the_router_fills_gaps_and_never_overrules_the_rules():
    said = '{"skill": "chat", "effort": "hard"}'
    assert router.settle(router.Route(skill="code"), said) == router.Route(skill="code", effort="hard")
    assert router.settle(router.Route(), '{"skill": "review", "effort": "easy"}').skill == "chat"
    assert len(router.question("x" * 100_000)) < 6_000


# --- the file ---
@pytest.mark.parametrize("content", [{"router": "big:480b-cloud"}, {"models": {"code": "big-cloud"}},
                                     {"models": {"paint": "x"}}, {"levels": {"code": "huge"}}, {"other": 1}])
def test_a_bad_file_is_refused(tmp_path, content):
    with pytest.raises(ValueError):
        crew.load(file(tmp_path, content))


def test_no_file_or_a_notepad_file(tmp_path):
    assert crew.load(None) is None and crew.load(tmp_path / "none.json") is None
    (tmp_path / "bom.json").write_text("{}", encoding="utf-8-sig")
    assert crew.load(tmp_path / "bom.json").thinking


# --- the real runner ---
def test_ollama_gets_the_options_and_only_then():
    sent = []

    def handler(request):
        sent.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["thinking"], "thinking": {"values": ["low", False]}})
        return httpx.Response(200, text='{"response": "hi", "done": true}')

    async def go():
        runner = OllamaRunner("http://ollama")
        await runner.aclose()
        runner._http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://ollama")
        found = await runner.abilities("m")
        assert await runner.abilities("m") is found and found.values == ["low", False]  # Asked once.
        await runner.generate("p", "m", lambda: None)
        await runner.generate("p", "m", lambda: None, think=False, images=["aGk="], form=router.FORM)
        await runner.unload("m")
    asyncio.run(go())
    assert [path for path, _ in sent] == ["/api/show"] + ["/api/generate"] * 3
    assert not {"think", "images", "format"} & set(sent[1][1])
    assert sent[2][1]["think"] is False and sent[2][1]["images"] == ["aGk="] and sent[2][1]["format"] == router.FORM
    assert sent[3][1] == {"model": "m", "keep_alive": 0}


# --- whole tasks ---
def test_a_text_task_is_sorted_planned_and_written_in_turn(client, app, tmp_path):
    enable_pc(client)
    task_id = add_task(client)
    models = Models(small_1='{"skill": "chat", "effort": "hard"}', planner_1="1. Think", talker_1="done")
    work(app, tmp_path, models, crew_file=file(tmp_path), context_tokens=16384)
    assert models.log == ["small:1", "-small:1", "planner:1", "-planner:1", "talker:1"]  # Never two at once.
    (_, asked, sorting), (_, _, planning), (_, prompt, writing) = models.calls
    assert sorting == {"think": "low", "form": router.FORM}  # This model cannot switch it off.
    assert planning == {"think": "high"} and writing == {"think": "medium"}
    assert "1. Think" in prompt and "It is advice" in prompt
    saved = result(tmp_path, task_id)
    assert saved["model"] == "talker:1" and "1. Think" not in saved["prompt"]
    assert saved["steps"] == ["route: chat, hard (small:1)", "plan: planner:1, thinking high",
                              "chat: talker:1, thinking medium"]


def test_failing_or_missing_helpers_cost_nothing(client, app, tmp_path):
    enable_pc(client)
    task_id = add_task(client)
    models = Models(missing=("planner:1", "talker:1"), small_1=RunnerError("no"), **{"llama3.2": "done"})
    work(app, tmp_path, models, crew_file=file(tmp_path), context_tokens=16384)
    assert result(tmp_path, task_id)["model"] == "llama3.2"
    assert [m for m, *_ in models.calls] == ["small:1", "llama3.2"]


def test_only_the_level_with_an_empty_file_and_nothing_without_one(client, app, tmp_path):
    enable_pc(client)
    first = add_task(client)
    models = Models(**{"llama3.2": ["one", "two"]})
    work(app, tmp_path, models, crew_file=file(tmp_path, {}))
    second = add_task(client)
    work(app, tmp_path, models)
    assert [options for *_, options in models.calls] == [{"think": "low"}, {}]
    assert result(tmp_path, first)["steps"] and result(tmp_path, second)["steps"] == []


def repo(client, tmp_path, prompt):
    folder = make_repo(tmp_path / "repos")
    (folder / "mock.png").write_bytes(b"picture")
    sh(folder, "add", "-A")
    sh(folder, "commit", "-q", "-m", "a picture")
    enable(client)
    return repo_run(client, register(client), chain_reviews=False, topic=prompt)


def test_a_repo_task_uses_eyes_planner_and_coder(client, app, tmp_path):
    run_id = repo(client, tmp_path, "Make calc.py look like mock.png")
    models = Models(small_1='{"skill": "chat", "effort": "hard"}', eyes_1="A red button", planner_1="1. Change calc.py", coder_1=GOOD)
    work(app, tmp_path, models, crew_file=file(tmp_path), context_tokens=16384)
    assert detail(client, run_id)["tasks"][0]["status"] == "done"
    assert [m for m, *_ in models.calls] == ["small:1", "eyes:1", "planner:1", "coder:1"]
    _, look, plan, code = models.calls
    assert look[2]["images"] == ["cGljdHVyZQ=="]
    assert "A red button" in plan[1] and "=== FILE: calc.py ===" in plan[1]
    assert "A red button" in code[1] and "1. Change calc.py" in code[1] and code[2] == {"think": "high"}


def test_a_file_only_the_planner_saw_may_not_be_replaced(tmp_path):
    from test_worker_repo_tools import assignment

    from coordinator.models import Task
    from worker_node.repo_task import RepoTask
    from worker_node.schemas import TaskPayload
    make_repo(tmp_path / "repos")
    task = Task(task_id="t", topic="t", created_at=0, run_id="abcdef123456", attempt=1)
    job = RepoTask(tmp_path / "repos", task, assignment(), TaskPayload(prompt="Fix calc.py"), 16384)
    job.tree.create()
    try:
        assert "=== FILE: calc.py ===" in asyncio.run(job.brief("seen")) and not job.shown and job.notes == ""
        asyncio.run(job.prompt())
        assert job.shown == {"calc.py"}
    finally:
        job.tree.close()


def test_a_model_named_on_the_task_writes_the_answer(client, app, tmp_path):
    enable_pc(client)
    task_id = add_task(client, payload={"prompt": "p", "model": "judge:1"})
    models = Models(small_1='{"skill": "chat", "effort": "easy"}', judge_1="done")
    work(app, tmp_path, models, crew_file=file(tmp_path), context_tokens=16384)
    assert result(tmp_path, task_id)["model"] == "judge:1"


def test_a_task_that_comes_back_does_not_repeat_its_steps(tmp_path):
    """Its answer may still be being written, and another step would stop that."""
    from types import SimpleNamespace

    from coordinator.models import Task
    from worker_node.executor import Executor
    from worker_node.jobs import Jobs
    from worker_node.schemas import TaskPayload
    models = Models(small_1='{"skill": "chat", "effort": "easy"}')
    settings = WorkerSettings(coordinator_url="http://c", worker_auth_token="t", node_id="pc", output_dir=tmp_path,
                              crew_file=file(tmp_path))
    jobs = Jobs(60)
    jobs.check = lambda job: None
    ex = Executor(SimpleNamespace(), jobs, models, settings)
    task, payload = Task(task_id="t", topic="t", created_at=0), TaskPayload(prompt="p")
    job = SimpleNamespace(task_id="t", lease_id="l")

    async def go():
        first = await ex.crew.prepare(job, task, payload)
        assert await ex.crew.prepare(job, task, payload) is first and len(models.calls) == 1
        models.says["small:1"] = "{}"
        await ex.crew.prepare(job, task.model_copy(update={"failures": 1}), payload)  # A new attempt.
        assert len(models.calls) == 2
    asyncio.run(go())


def test_switching_compute_off_stops_the_steps(client, app, tmp_path):
    enable_pc(client)
    add_task(client)
    models = Models(small_1="", talker_1="done")

    async def off(jobs, job):
        ask = models.generate

        async def generate(prompt, model, check, **options):
            jobs.compute_enabled = False  # While the router model is at work.
            return await ask(prompt, model, lambda: None, **options)
        models.generate = generate
    work(app, tmp_path, models, during=off, crew_file=file(tmp_path), context_tokens=16384)
    assert models.log == ["small:1"]


# --- preflight ---
def look(tmp_path, content, tags, capabilities=("vision",), vram=20_000, context_tokens=16384):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "size": s} for n, s in tags.items()]})
        return httpx.Response(200, json={"capabilities": list(capabilities)})

    async def go():
        settings = WorkerSettings(coordinator_url="http://c", worker_auth_token="t", node_id="pc",
                                  context_tokens=context_tokens, crew_file=content and file(tmp_path, content))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await crew_check.check(settings, http, vram)
    return asyncio.run(go())


def test_preflight_names_what_is_wrong_with_the_crew(tmp_path):
    mini = {"router": "small", "models": {"see": "eyes:1"}}
    good = {"small:latest": 1, "eyes:1": 1}
    assert look(tmp_path, None, {}) == []
    assert [c.status for c in look(tmp_path, mini, good)] == ["pass"]
    assert "ollama pull eyes:1" in str(look(tmp_path, mini, {"small:latest": 1}))
    assert "cannot see" in str(look(tmp_path, mini, good, capabilities=()))
    assert "Larger" in str(look(tmp_path, mini, {**good, "eyes:1": 30_000 * 1024**2}))
    assert "WORKER_CONTEXT_TOKENS" in str(look(tmp_path, mini, good, context_tokens=None))
    assert "cannot be used" in str(look(tmp_path, {"router": "a-cloud"}, good))


# --- tests first ---
SPEC = "from calc import add\n\n\ndef test_spec():\n    assert add(1, 1) == 2\n"
FIRST = {"tests_first": True}


def repo_task(client, app, tmp_path, crew_file, replies, rounds=1, **extra):
    """One developer task on the demo repo. Returns it as it stands, and the pretend model."""
    make_repo(tmp_path / "repos")
    enable(client)
    run_id = repo_run(client, register(client), chain_reviews=False, **extra)
    runner = Runner(*replies)
    for _ in range(rounds):
        work(app, tmp_path, runner, crew_file=file(tmp_path, crew_file))
    return next(t for t in detail(client, run_id)["tasks"] if t["role"] == "developer"), runner


def test_tests_are_written_and_committed_before_the_code(client, app, tmp_path):
    task, runner = repo_task(client, app, tmp_path, FIRST, [block("tests/test_add_spec.py", SPEC) + BAD, GOOD])
    assert "Do NOT do the task yet" in runner.prompts[0] and "return a - b" in runner.prompts[0]
    assert "tests/test_add_spec.py. They are shown below" in runner.prompts[1] and "assert add(1, 1) == 2" in runner.prompts[1]
    assert "return a - b" in runner.prompts[1]  # The code that came with the tests was left out.
    assert task["status"] == "done" and task["attempt"] == 1


def test_a_failing_first_test_sends_the_code_back_and_may_be_corrected(client, app, tmp_path):
    wrong = SPEC.replace("== 2", "== 3")
    task, runner = repo_task(client, app, tmp_path, FIRST, [block("tests/test_add_spec.py", wrong), GOOD], rounds=1)
    assert task["status"] == "queued"  # Sent back.
    again = Runner(GOOD + block("tests/test_add_spec.py", SPEC))
    work(app, tmp_path, again, crew_file=file(tmp_path, FIRST))
    assert len(again.prompts) == 1 and "assert add(1, 1) == 3" in again.prompts[0]  # Only written before the first try.


@pytest.mark.parametrize("useless", [
    "I would test add.\n", block("tests/test_add_spec.py", "def broken(:\n"), block("tests/test_calc.py", SPEC), block("tests/conftest.py", "x = 1\n"),
    block("tests/other.py", SPEC)])
def test_useless_first_tests_cost_nothing(client, app, tmp_path, useless):
    replies = [useless, *([useless] if "===" not in useless else []), GOOD]
    task, runner = repo_task(client, app, tmp_path, FIRST, replies)
    assert task["status"] == "done" and task["attempt"] == 1 and "were written first" not in runner.prompts[-1]


def test_no_first_tests_when_off_or_out_of_scope(client, app, tmp_path):
    assert len(repo_task(client, app, tmp_path, {}, [GOOD])[1].prompts) == 1
