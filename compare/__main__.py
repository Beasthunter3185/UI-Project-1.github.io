"""python -m compare --crew crew.json --context 32768 --allow-checks"""

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import tempfile
from pathlib import Path

from worker_node import crew
from worker_node.runner import OllamaRunner, RunnerError
from worker_node.thinking import Skill

from . import tasks
from .lab import Lab
from .report import TITLES, Row, render
from .two_pcs import TwoPcs

VERSION = 4  # Raise it when the tasks, or how the app treats an answer, change: older results then no longer count.
HERE = "http://127.0.0.1:11434"


def _arguments(argv):
    p = argparse.ArgumentParser(prog="python -m compare", description="One local model against a crew of them, on 20 small tasks.")
    p.add_argument("--crew", type=Path, required=True, help="the crew file (docs/crew.md)")
    p.add_argument("--context", type=int, required=True, help="context in tokens, for example 32768")
    p.add_argument("--allow-checks", action="store_true", help="needed: tests run code the models wrote, as you, without a sandbox")
    p.add_argument("--second-pc", metavar="URL", help="Ollama on another PC of yours, for every model but the one that writes")
    p.add_argument("--ways", default="", help="only some of: one,tests,crew,two")
    p.add_argument("--tasks", default="", help="only some tasks, by name")
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument("--ollama", default=HERE)
    p.add_argument("--out", type=Path, default=Path(__file__).with_name("results"))
    return p.parse_args(argv)


def _setup(file: crew.CrewFile, context: int, way: str) -> str:
    """Results of other models or settings must not be mixed in, so they get another name. The one model
    alone does not depend on the rest of the crew."""
    said = {"version": VERSION, "context": context, "thinking": file.thinking, "code": file.models[Skill.CODE], "levels": file.levels.get(Skill.CODE)}
    if way == "tests":
        said |= {"tests_first": True}
    elif way != "one":
        crew_said = file.model_dump(mode="json")
        if not file.tests_first:  # Left out, so that results from before this setting still count.
            del crew_said["tests_first"]
        said = {"version": VERSION, "context": context, "crew": crew_said}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:12]


def _rows(path: Path) -> list[Row]:
    found = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            found.append(Row.model_validate_json(line))
        except ValueError:
            continue  # Cut off when the PC was switched off in the middle of a line.
    return found


async def _missing(url: str, names: set[str]) -> list[str]:
    runner = OllamaRunner(url)
    try:
        there = await runner.list_models()
    finally:
        await runner.aclose()
    return sorted(n for n in names if n not in there and f"{n}:latest" not in there)


async def run(args, file: crew.CrewFile, samples: list[tasks.Sample], ways: list[str], make_runner=None) -> list[Row]:
    writer = file.models[Skill.CODE]
    helpers = set(file.names()) - {writer}
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "results.jsonl"
    setups = {way: _setup(file, args.context, way) for way in ways}

    def current() -> list[Row]:
        return [r for r in _rows(path) if setups.get(r.way) == r.setup]

    def runner(way: str):
        here = OllamaRunner(args.ollama, args.context)
        return TwoPcs(here, OllamaRunner(args.second_pc, args.context), helpers) if way == "two" else here

    with tempfile.TemporaryDirectory(prefix="compare-crew-", ignore_cleanup_errors=True) as folder:
        crews = {way: args.crew.resolve() for way in ways}
        for way in {"one", "tests"} & set(ways):  # The same thinking levels, so only the one thing differs.
            crews[way] = Path(folder) / f"{way}.json"
            crews[way].write_text(json.dumps({"thinking": file.thinking, "levels": file.model_dump(mode="json")["levels"],
                                              "tests_first": way == "tests"}), encoding="utf-8")
        for way in ways:
            done = {(r.task, r.round) for r in current() if r.way == way}
            todo = [(n, s) for n in range(1, args.rounds + 1) for s in samples if (s.name, n) not in done]
            if not todo:
                continue
            print(f"\n{TITLES[way]}: {len(todo)} to do" + (f", {len(done)} done before" if done else ""), flush=True)
            async with Lab((make_runner or runner)(way), writer, crews[way], args.context,
                           reviews=way in ("crew", "two") and Skill.REVIEW in file.models, refused=args.out / "refused") as lab:
                for at, (number, sample) in enumerate(todo, 1):
                    result = await lab.solve(sample, f"{way}-{sample.name}-round-{number}")
                    row = Row(**result.model_dump(), setup=setups[way], way=way, task=sample.name, level=sample.level, round=number)
                    with path.open("a", encoding="utf-8") as out:  # At once: a stopped comparison goes on here.
                        out.write(row.model_dump_json() + "\n")
                    print(f"  {at}/{len(todo)} {sample.name} ({sample.level}): {row.outcome}, {row.attempts} attempt(s), {row.seconds:.0f} s", flush=True)
    return current()


async def _start(args, file, samples, ways) -> int:
    writer = file.models[Skill.CODE]
    helpers = set(file.names()) - {writer}
    try:
        missing = [(args.ollama, n) for n in await _missing(args.ollama, {writer} | (helpers if "crew" in ways else set()))]
        if "two" in ways:
            missing += [(args.second_pc, n) for n in await _missing(args.second_pc, helpers)]
    except RunnerError as exc:
        print(f"Ollama does not answer: {exc}", file=sys.stderr)
        return 2
    for url, name in missing:
        print(f"{name} is not installed at {url}. Run there: ollama pull {name}", file=sys.stderr)
    if missing:
        return 2
    text = render(await run(args, file, samples, ways))
    (args.out / "summary.md").write_text(text, encoding="utf-8")
    print(f"\n{text}\nSaved in {args.out / 'summary.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        if not args.allow_checks:
            raise ValueError("add --allow-checks if you agree: the tests run code the models wrote, under your account and without a sandbox")
        if sys.version_info < (3, 12):
            raise ValueError("Python 3.12 or newer is needed")
        if not 2048 <= args.context <= 1_048_576 or args.rounds < 1:
            raise ValueError("--context must be 2048 or more, and --rounds 1 or more")
        file = crew.load(args.crew)
        if file is None:
            raise ValueError(f"there is no file {args.crew}")
        if Skill.CODE not in file.models:
            raise ValueError('the crew file must name a model for "code": it is the one that is also tried alone')
        ways = args.ways.split(",") if args.ways else ["one", "crew", *(["two"] if args.second_pc else [])]
        if set(ways) - set(TITLES) or ("two" in ways and not args.second_pc):
            raise ValueError("--ways may name one, tests, crew and two; two needs --second-pc")
        if set(file.names()) == {file.models[Skill.CODE]} and set(ways) - {"one", "tests"}:
            raise ValueError("the crew file names only one model, so there is nothing to compare")
        samples = tasks.load([t for t in args.tasks.split(",") if t])
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.ERROR)
    logging.getLogger("worker_node").setLevel(logging.CRITICAL)
    try:
        return asyncio.run(_start(args, file, samples, ways))
    except KeyboardInterrupt:
        print("\nStopped. The same command goes on from here.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
