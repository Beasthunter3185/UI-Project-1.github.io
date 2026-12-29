"""The 20 small coding tasks. Each file in tasks/ has a start, a request, a check the models never see, and a
solution, which only the project's own tests use to prove that the hidden check is fair."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

FOLDER = Path(__file__).with_name("tasks")
LEVELS = ("easy", "normal", "hard")


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = ""
    level: Literal["easy", "normal", "hard"]
    prompt: str
    files: dict[str, str]
    hidden: str
    solution: dict[str, str]


def load(names: list[str] | None = None) -> list[Sample]:
    found = {f.stem: f for f in FOLDER.glob("*.json")}
    for name in names or []:
        if name not in found:
            raise ValueError(f"there is no task {name!r}; there are: {', '.join(sorted(found))}")
    samples = [Sample.model_validate_json(found[n].read_text(encoding="utf-8")).model_copy(update={"name": n})
               for n in names or sorted(found)]
    return sorted(samples, key=lambda s: LEVELS.index(s.level))
