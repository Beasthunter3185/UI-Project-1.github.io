"""Tests the tests: breaks the code on purpose, one small change at a time, and reports the changes no test notices.

    pip install pytest-cov pytest-xdist
    python scripts/try_the_tests.py [--count 100] [--only coordinator/leases.py ...] [--rules] [--seed 1]

It works in copies in a temporary folder and never changes this checkout. --rules takes only refusals ("if ...: raise/return"): the
most dangerous thing to lose. Not every miss is a hole: some changes make no difference (a log line, a second lock on the same door).
A miss means: read that line and ask what would go wrong. Python only. With four processor cores, 100 changes take about 15 minutes."""
import argparse
import ast
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

ROOT = Path(__file__).resolve().parents[1]
CODE = ("coordinator", "worker_node", "dashboard", "publisher", "worker_app")
OTHER = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">", ast.Eq: "!=", ast.NotEq: "==", ast.In: "not in", ast.NotIn: "in", ast.Is: "is not", ast.IsNot: "is"}
SQL = ((" AND ", " OR "), ("IS NOT NULL", "IS NULL"), ("IS NULL", "IS NOT NULL"), (" != ", " = "), (" < ", " > "), (" > ", " < "), ("NOT EXISTS", "EXISTS"))
SECONDS = 60  # One change makes some loops endless; that counts as noticed.


def changes(path: str) -> list[dict]:
    raw = (ROOT / path).read_bytes()
    tree, starts = ast.parse(raw), [0]
    for line in raw.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    found, skip = [], set()

    def span(node):
        return starts[node.lineno - 1] + node.col_offset, starts[node.end_lineno - 1] + node.end_col_offset

    def add(kind, node, a, b, new):
        try:
            compile(raw[:a] + new.encode() + raw[b:], path, "exec")
        except SyntaxError:
            return
        found.append({"path": path, "line": node.lineno, "kind": kind, "a": a, "b": b, "new": new, "old": raw[a:b].decode()})

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).startswith(("log.", "logging.")):
            skip |= {id(n) for n in ast.walk(node)}
        for name in ("annotation", "returns"):
            if getattr(node, name, None) is not None:
                skip |= {id(n) for n in ast.walk(getattr(node, name))}
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.If):
            rule = isinstance(node.body[-1], (ast.Raise, ast.Return, ast.Continue))
            add("rule removed" if rule else "never", node, *span(node.test), "False")
        elif isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = span(node.left)[1], span(node.comparators[0])[0]
            sign = ast.unparse(ast.Compare(ast.Name("x"), node.ops, [ast.Name("y")]))[2:-2]
            if sign in raw[a:b].decode():
                add("other sign", node, a, b, raw[a:b].decode().replace(sign, OTHER[type(node.ops[0])], 1))
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2:
            a, b = span(node.values[0])[1], span(node.values[1])[0]
            one, two = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
            add("and/or", node, a, b, re.sub(rf"\b{one}\b", two, raw[a:b].decode(), count=1))
        elif isinstance(node, ast.Return) and node.value is not None:
            add("returns nothing", node, *span(node.value), "None")
        elif isinstance(node, ast.Expr) and isinstance(node.value, (ast.Call, ast.Await)):
            add("step left out", node, *span(node), "pass")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"\b(SELECT|UPDATE|WHERE)\b", node.value):
            text = raw[slice(*span(node))].decode()
            for old, new in SQL:
                if old in text:
                    add("query", node, *span(node), text.replace(old, new, 1))
    return found


def pytest(folder: Path, *args: str, **more) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=folder, stdin=subprocess.DEVNULL,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, start_new_session=os.name != "nt", **more)


def lines_of_tests(work: Path) -> dict[tuple[str, int], list[str]]:
    import coverage
    (work / "rc").write_text(f"[run]\nsource = {','.join(CODE)}\ndata_file = {(work / 'data').as_posix()}\n")
    copy_to(work / "map")
    if pytest(work / "map", "-n", "auto", "--cov", f"--cov-config={work / 'rc'}", "--cov-context=test", "--cov-report=").wait():
        sys.exit("The tests must pass before they can be tested.")
    data, found = coverage.CoverageData(basename=str(work / "data")), {}
    data.read()
    for file in data.measured_files():
        path = Path(file).relative_to((work / "map").resolve()).as_posix()
        for line, tests in data.contexts_by_lineno(file).items():
            found[path, line] = sorted({t.rsplit("|", 1)[0] for t in tests if "|" in t})
    return found


def copy_to(folder: Path) -> Path:
    folder.mkdir()
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    for name in names:
        if name and (ROOT / name).is_file():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, folder / name)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)  # Some tests ask git about this repo.
    return folder


def noticed(folder: Path, change: dict, tests: list[str]) -> bool:
    file = folder / change["path"]
    raw = file.read_bytes()
    file.write_bytes(raw[:change["a"]] + change["new"].encode() + raw[change["b"]:])
    try:
        with open(folder.with_suffix(".log"), "w") as log:  # A file: a helper left behind would hold a pipe open.
            run = pytest(folder, "-x", "-p", "no:xdist", "-p", "no:cov", f"--basetemp={folder}-tmp", *tests, stdout=log, stderr=log)
            try:
                return run.wait(SECONDS + 2 * len(tests)) != 0
            except subprocess.TimeoutExpired:
                return True
            finally:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(run.pid)], capture_output=True)
                else:
                    try:
                        os.killpg(run.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                run.wait()
    finally:
        file.write_bytes(raw)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--count", type=int, default=100)
    ask.add_argument("--only", nargs="*", default=[])
    ask.add_argument("--rules", action="store_true")
    ask.add_argument("--seed", type=int, default=1)
    args = ask.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        work = Path(name).resolve()
        by_line = lines_of_tests(work)
        size = Counter(t for tests in by_line.values() for t in tests)
        paths = args.only or [p.relative_to(ROOT).as_posix() for d in CODE for p in sorted((ROOT / d).rglob("*.py"))]
        every = [c for p in paths for c in changes(p) if not args.rules or c["kind"] == "rule removed"]
        tested = [c for c in every if by_line.get((c["path"], c["line"]))]
        print(f"{len(every)} changes possible, {len(every) - len(tested)} of them on lines no test runs.", flush=True)
        random.Random(args.seed).shuffle(tested)
        tested, free = tested[:args.count], Queue()
        for number in range(max(1, min(8, os.cpu_count() or 1))):
            free.put(copy_to(work / f"copy{number}"))

        def one(change: dict) -> bool:
            folder = free.get()
            try:  # The most focused tests first: those that run the least code.
                ok = noticed(folder, change, sorted(by_line[change["path"], change["line"]], key=lambda t: size[t]))
            finally:
                free.put(folder)
            if not ok:
                print(f"NOT NOTICED  {change['path']}:{change['line']}  {change['kind']}: {' '.join(change['old'].split())[:120]}", flush=True)
            return ok

        with ThreadPoolExecutor(free.qsize()) as pool:
            good = sum(pool.map(one, tested))
        print(json.dumps({"changes": len(tested), "noticed": good, "percent": round(100 * good / max(1, len(tested)))}))


if __name__ == "__main__":
    main()
