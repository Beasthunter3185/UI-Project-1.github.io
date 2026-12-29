"""Which tests failed, read from what a test run printed. Pure.

Only an answer that is complete counts: the names found must be as many as the run says failed. Otherwise a new failure could hide
behind an old one, so the answer is then None: nobody can tell."""

import re

_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_PYTEST_END = re.compile(r"^=*\s*(\d+ [a-z]+(?:, \d+ [a-z]+)*) in [\d.:]+s", re.M)
_PYTEST = re.compile(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", re.M)
_MOCHA_END = re.compile(r"^\s*(\d+) failing\b.*$", re.M)
_MOCHA = re.compile(r"^ {2}\d+\) (.+?):\s*$", re.M | re.S)
_JEST_END = re.compile(r"^Tests:\s.*?(\d+) failed", re.M)
_JEST = re.compile(r"^ {2}\u25cf (.+?)\s*$", re.M)
_VITEST_END = re.compile(r"^\s*Tests\s+(\d+) failed", re.M)
_VITEST = re.compile(r"^\s*(?:\u23af*\s*)?FAIL\s+(\S.*? > .+?)\s*$", re.M)
_NODE_END = re.compile(r"^(?:#|\u2139) fail (\d+)\s*$", re.M)
_NODE = re.compile(r"^\u2716 (.+?)(?: \([\d.]+ms\))?\s*$", re.M)
_NODE_LIST = "\u2716 failing tests:\n"  # Above it, suites are marked like tests; below it are only tests.
_TAP = re.compile(r"^\s*not ok \d+ - (.+?)\s*\n\s*---\n(?:(?!\s*\.\.\.\n).*\n)*?\s*failureType: '(\w+)'", re.M)
_CARGO_END = re.compile(r"^test result: \w+\. \d+ passed; (\d+) failed", re.M)
_CARGO = re.compile(r"^test (.+?) \.\.\. FAILED\s*$", re.M)
_GO = re.compile(r"^\s*--- FAIL: (\S+)", re.M)
# A whole file that could not be loaded is not in the counts above.
_NOT_LOADED = re.compile(r"\u25cf Test suite failed to run|^\s*FAIL\s+\S+ \[ .+ \]\s*$|\[(?:build|setup) failed\]|error: could not compile", re.M)


def _unique(found) -> list[str]:
    return list(dict.fromkeys(" ".join(name.split()) for name in found if name))


def _pytest(text: str) -> tuple[list[str], int]:
    ends = [dict((word.rstrip("s"), int(n)) for n, word in re.findall(r"(\d+) ([a-z]+)", end)) for end in _PYTEST_END.findall(text)]
    count = sum(end.get("failed", 0) + end.get("error", 0) for end in ends)
    return (_unique(_PYTEST.findall(text)) if count else []), count


def _mocha(text: str) -> tuple[list[str], int]:
    names, count, ends = [], 0, list(_MOCHA_END.finditer(text))
    for end, after in zip(ends, [*ends[1:], None]):  # Before that line, "1) title" is only the running list.
        names += _MOCHA.findall(text[end.end():after.start() if after else None])
        count += int(end[1])
    return _unique(names), count


def _counted(end: re.Pattern, name: re.Pattern):
    def read(text: str) -> tuple[list[str], int]:
        count = sum(int(n) for n in end.findall(text))
        return (_unique(name.findall(text)) if count else []), count
    return read


def _node(text: str) -> tuple[list[str], int]:
    names = [n for part in text.split(_NODE_LIST)[1:] for n in _NODE.findall(part)] if _NODE_LIST in text else \
        [name for name, kind in _TAP.findall(text) if kind != "subtestsFailed"]
    count = sum(int(n) for n in _NODE_END.findall(text))
    return (_unique(names) if count else []), count


def _go(text: str) -> tuple[list[str], int]:
    names = _unique(_GO.findall(text))  # It prints no count, but one line for every test that failed.
    return names, len(names)


_READERS = (_pytest, _mocha, _counted(_JEST_END, _JEST), _counted(_VITEST_END, _VITEST), _node, _counted(_CARGO_END, _CARGO), _go)


def failures(output: str) -> list[str] | None:
    text = _COLOUR.sub("", output).replace("\r\n", "\n")
    if _NOT_LOADED.search(text):
        return None
    names = []
    for read in _READERS:
        found, count = read(text)
        if len(found) != count:
            return None
        names += found
    return names or None


def crashed(output: str) -> bool:
    """True if nothing in it looks like a check of a result that failed: the test, or the code, ended in an error."""
    text = _COLOUR.sub("", output)
    if said := re.findall(r"^E\s+(\S.*)", text, re.M):  # Pytest also quotes the test's own lines, so only these count.
        return not any(re.match(r"assert\b|AssertionError|Failed: DID NOT RAISE", line) for line in said)
    return re.search(r"AssertionError|ERR_ASSERTION|\bexpect(?:ed|\()|panicked at", text, re.I) is None


def not_loaded(names: list[str]) -> bool:
    """Pytest and node name a whole file they could not load like a test, by its path alone."""
    return any(re.search(r"\.(py|[cm]?[jt]sx?)$", name) for name in names)
