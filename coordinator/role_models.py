"""Ordered model lists per role ("use this one, or else that one"). Pure schemas.

A list names providers and models only, never a key or a URL. hierarchy.py applies it.
"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

LOCAL = "ollama"  # Same value as routing.LOCAL: the worker on the PC.
MAX_CHOICES = 5
RunRole = Literal["developer", "tester", "contrarian"]
PlanRole = Literal["planner", "critic", "assistant", "assistant_planner"]
TurnRole = Literal["tester", "contrarian"]  # Only reviewers take turns (hierarchy.py).
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"  # Same rule as routing._MODEL.


class ModelChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1, max_length=64)  # "ollama" or a registered provider.
    # None: the provider's (or the worker's) default at the time of use.
    model: str | None = Field(default=None, max_length=200, pattern=MODEL_PATTERN)


def _distinct(choices: list[ModelChoice]) -> list[ModelChoice]:
    # A task's place in the list is found by (provider, model), so a pair may appear once.
    pairs = [(c.provider_id, c.model) for c in choices]
    if len(set(pairs)) != len(pairs):
        raise ValueError("the same provider and model appear twice")
    return choices


Choices = Annotated[list[ModelChoice], Field(min_length=1, max_length=MAX_CHOICES),
                    AfterValidator(_distinct)]
RunModels = dict[RunRole, Choices]


def is_cloud_model(name: str | None) -> bool:
    """Ollama serves these from its own servers, so the prompt would leave the PC."""
    return (name or "").lower().endswith(("-cloud", ":cloud"))


def dump(models: dict) -> dict:
    """JSON-ready, without the nulls."""
    return {role: [c.model_dump(exclude_none=True) for c in choices]
            for role, choices in models.items()}
