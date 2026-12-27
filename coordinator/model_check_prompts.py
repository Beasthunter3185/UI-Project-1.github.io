"""The fixed reviews of model_check.py. Written here, so a check never sends anyone's code. Pure."""

from .prompting import build_prompt

GOOD = ("Write a Python function is_even(n) that returns True if the whole number n is even, else False.",
        "def is_even(n):\n    return n % 2 == 0\n")
BUG = ("Write a Python function largest(numbers) that returns the largest number of a list that is not "
       "empty. It must also be right when all numbers are negative.",
       "def largest(numbers):\n    best = 0\n    for number in numbers:\n        if number > best:\n"
       "            best = number\n    return best\n")
_LONG = ("Write a Python module of small functions. Every function must return exactly what its "
         "docstring says.")
_KINDS = (("Return a plus b.", "a + b"), ("Return a minus b.", "a - b"), ("Return a times b.", "a * b"),
          ("Return the larger of a and b.", "max(a, b)"), ("Return the smaller of a and b.", "min(a, b)"),
          ("Return True if a equals b.", "a == b"))
SIZES = (60_000, 24_000, 10_000)  # Characters of code, largest first.


def _long_code(size: int) -> str:
    """Correct functions with one wrong one near the start, where a cut-off prompt loses it."""
    parts, used = [], 0
    while used < size:
        n = len(parts)
        says, does = _KINDS[n % len(_KINDS)]
        if n == 12:  # Its docstring asks for a sum.
            does = "a - b"
        parts.append(f'def step_{n:04d}(a, b):\n    """{says}"""\n    return {does}\n')
        used += len(parts[-1]) + 1
    return "\n".join(parts)


def review(case: tuple[str, str]) -> str:
    return build_prompt(case[0], None, True, case[1])


def long_review(size: int) -> str:
    return review((_LONG, _long_code(size)))
