"""Preflight's look at the crew file: can it be read, and is every model in it installed and able?"""

import httpx

from coordinator.checkup import Check, failed, passed, warned

from . import crew, fit
from .config import WorkerSettings
from .thinking import Skill

NAME = "Crew"


async def check(settings: WorkerSettings, http: httpx.AsyncClient, vram_mb: int | None) -> list[Check]:
    """Nothing at all without a crew file: one model per PC is the normal case."""
    try:
        file = crew.load(settings.crew_file)
    except ValueError as exc:
        return [failed(NAME, f"The crew file cannot be used ({exc}), so one model does everything.",
                       "Correct it as shown in docs/crew.md.")]
    if file is None:
        return []
    url = str(settings.ollama_url).rstrip("/")
    try:
        tags = await http.get(f"{url}/api/tags", timeout=5)
        sizes = {m["name"]: m.get("size") or 0 for m in tags.json().get("models") or []}
    except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError):
        return [warned(NAME, "The crew file is fine; its models were not checked (no Ollama).", "Start Ollama.")]
    known = {name: sizes.get(name, sizes.get(f"{name}:latest")) for name in file.names()}
    checks = []
    missing = [name for name, size in known.items() if size is None]
    if missing:
        checks.append(warned(NAME, f"Not installed, so left out: {', '.join(missing)}.",
                             "Run: " + "; ".join(f"ollama pull {name}" for name in missing)))
    large = [name for name, size in known.items() if size and vram_mb and size // fit.MB > vram_mb]
    if large:
        checks.append(warned(NAME, f"Larger than this PC's graphics memory, so slow: {', '.join(large)}.",
                             "Use a smaller version of it."))
    eyes = file.models.get(Skill.SEE)
    if eyes and eyes not in missing:
        try:
            shown = await http.post(f"{url}/api/show", json={"model": eyes}, timeout=10)
            able = shown.json().get("capabilities")
        except (httpx.HTTPError, ValueError, AttributeError):
            able = None
        if able is not None and "vision" not in able:
            checks.append(warned(NAME, f"{eyes} is listed for pictures but cannot see them.",
                                 "List a model with vision under \"see\"."))
    if not settings.context_tokens and {Skill.SEE, Skill.PLAN} & set(file.models):
        checks.append(warned(NAME, "Pictures and planning are left out while WORKER_CONTEXT_TOKENS is not set.",
                             "Set it, or Context in tokens in the Worker app."))
    return checks or [passed(NAME, f"{len(known)} model(s) listed and installed; "
                                   f"thinking level {'chosen per task' if file.thinking else 'left to each model'}.")]
