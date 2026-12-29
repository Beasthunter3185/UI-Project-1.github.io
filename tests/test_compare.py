"""The comparison of one model with a crew: fair tasks, the real app inside, honest words."""
import asyncio
import json

import pytest

from compare import __main__ as command
from compare import lab, tasks
from compare.report import Row, chance, render, verdict
from compare.two_pcs import TwoPcs
from coordinator.usage import Completion

SAMPLES = {s.name: s for s in tasks.load()}
CREW = {"router": "small", "models": {"code": "coder", "review": "judge"}}


def test_there_are_twenty_and_they_fit_a_run():
    assert len(SAMPLES) == 20 and all(len(s.prompt) <= 200 for s in SAMPLES.values())
    assert [s.level for s in tasks.load()] == ["easy"] * 5 + ["normal"] * 8 + ["hard"] * 7
    with pytest.raises(ValueError):
        tasks.load(["nope"])


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_the_hidden_check_is_fair(name):
    """It fails on the start, passes on the solution, and so does the test the models can see."""
    sample = SAMPLES[name]
    own = {n: t for n, t in sample.files.items() if not n.startswith("tests/")}
    solved = {**own, **sample.solution}

    async def go():
        return await asyncio.gather(lab.hidden_check(own, sample.hidden), lab.hidden_check(solved, sample.hidden),
                                    lab.hidden_check(solved, sample.files["tests/test_visible.py"]))
    assert asyncio.run(go()) == [False, True, True]


def blocks(files):
    return "".join(f"=== FILE: {n} ===\n{t}=== END FILE ===\n" for n, t in files.items())


class Models:
    """coder gives these answers in turn; judge passes everything; small sorts."""
    streamed = 0

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    async def list_models(self):
        return ["coder", "judge", "small"]

    async def generate(self, prompt, model, check, **options):
        check()
        self.asked.append(model)
        return Completion({"judge": "Fine.\nVERDICT: PASS", "small": '{"skill": "code", "effort": "easy"}'}.get(model) or self.answers.pop(0))

    async def aclose(self):
        pass


def arguments(tmp_path, *more, crew=CREW):
    file = tmp_path / "crew.json"
    file.write_text(json.dumps(crew), encoding="utf-8")
    return ["--crew", str(file), "--context", "16384", "--out", str(tmp_path / "out"), *more]


def compare(tmp_path, runners, names, ways=("one", "crew")):
    args = command._arguments(arguments(tmp_path))
    return asyncio.run(command.run(args, command.crew.load(args.crew), tasks.load(names), list(ways), lambda way: runners[way]))


def test_both_ways_through_the_real_app(tmp_path):
    right = blocks(SAMPLES["leap"].solution)
    wrong = right.replace("or year % 400 == 0", "")  # Passes the test the model sees, not the hidden one.
    runners = {"one": Models(wrong), "crew": Models("no files here", "still none", right)}
    one, team = compare(tmp_path, runners, ["leap"])
    assert (one.way, one.outcome, one.attempts) == ("one", "wrong", 1) and runners["one"].asked == ["coder"]
    assert (team.way, team.outcome, team.attempts) == ("crew", "solved", 2)
    assert runners["crew"].asked == ["small", "coder", "coder", "coder", "judge", "judge"]
    # The same command again has nothing left to do, so no model is asked.
    assert len(compare(tmp_path, {}, ["leap"])) == 2


def test_tests_first_is_measured_with_the_same_one_model(tmp_path):
    right = blocks(SAMPLES["leap"].solution)
    own = blocks({"tests/test_leap_spec.py": "from dates import is_leap\n\n\ndef test_1900():\n    assert not is_leap(1900)\n"})
    models = Models(own, right.replace("or year % 400 == 0", "or year % 400"), right)
    (row,) = compare(tmp_path, {"tests": models}, ["leap"], ["tests"])
    assert (row.way, row.outcome, row.attempts) == ("tests", "solved", 2) and models.asked == ["coder"] * 3


def test_older_results_still_count():
    file = command.crew.CrewFile.model_validate(CREW)
    setups = {way: command._setup(file, 32768, way) for way in ("one", "tests", "crew")}
    assert len(set(setups.values())) == 3
    assert setups["crew"] != command._setup(file.model_copy(update={"tests_first": True}), 32768, "crew")


def test_giving_up_is_not_solved(tmp_path):
    rows = compare(tmp_path, {"one": Models(*["nothing"] * 6)}, ["mean"], ["one"])
    assert [(r.outcome, r.attempts) for r in rows] == [("stopped", 3)] and "no file blocks" in rows[0].note
    kept = sorted((tmp_path / "out" / "refused").iterdir())
    assert [f.name for f in kept] == [f"one-mean-round-1-attempt-{n}.txt" for n in (1, 2, 3)] and kept[0].read_text() == "nothing"


def test_two_pcs_keep_their_own_models():
    class Pc(Models):
        def __init__(self, *names):
            super().__init__("x", "x", "x")
            self.names, self.gone = names, []

        async def list_models(self):
            return list(self.names)

        async def unload(self, model):
            self.gone.append(model)

    async def go():
        here, there = Pc("coder", "judge"), Pc("small:latest", "judge", "other")
        both = TwoPcs(here, there, {"small", "judge"})
        assert await both.list_models() == ["coder", "small:latest", "judge"]
        for model in ("small", "coder", "judge", "coder"):
            await both.generate("p", model, lambda: None)
            await both.unload("coder")
        assert here.asked == ["coder", "coder"] and there.asked == ["small", "judge"]
        assert here.gone == [] and there.gone == ["small"]
    asyncio.run(go())


def rows(way, solved, count=20):
    return [Row(setup="s", way=way, task=f"t{n}", level="easy", round=1, outcome="solved" if n < solved else "wrong", attempts=1, seconds=5)
            for n in range(count)]


def test_a_small_lead_is_not_called_a_win():
    assert chance(0, 0) == 1 and chance(5, 0) == 0.0625 and chance(6, 0) < 0.05 and chance(0, 6) == chance(6, 0)
    assert "Too close to call" in verdict(rows("one", 10) + rows("crew", 13), "crew")
    assert "Crew on this PC is better" in verdict(rows("one", 10) + rows("crew", 18), "crew")
    assert "One model alone is better" in verdict(rows("one", 18) + rows("crew", 10), "crew")
    text = render(rows("one", 10) + rows("crew", 13))
    assert "| One model | 10 of 20 | 10 | 0 | 1.0 | 5 s |" in text and "| t0 | easy | solved (5 s) | solved (5 s) |" in text


@pytest.mark.parametrize("more, crew, why", [
    ([], CREW, "--allow-checks"), (["--allow-checks"], {}, '"code"'), (["--allow-checks"], {"models": {"code": "a"}}, "only one model"),
    (["--allow-checks", "--ways", "two"], CREW, "--second-pc"), (["--allow-checks", "--tasks", "nope"], CREW, "there is no task")])
def test_what_it_refuses(tmp_path, capsys, more, crew, why):
    assert command.main(arguments(tmp_path, *more, crew=crew)) == 2
    assert why in capsys.readouterr().err
