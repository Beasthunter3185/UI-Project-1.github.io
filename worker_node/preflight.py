"""Can this PC do its part of a run? Read-only: it registers nothing and changes no setting.

    python -m worker_node.preflight          # uses the same environment variables as the worker
    python -m worker_node.preflight --app    # uses the worker app's saved settings (Windows)
    python -m worker_node.preflight --json   # the same, for a program to read

Exit code 0 when nothing failed (warnings allowed), 1 otherwise. Tokens are never printed.
"""

import argparse
import asyncio
import importlib.util
import os
import shutil
import sys

import httpx
from pydantic import ValidationError

from coordinator.checkup import Check, exit_code, failed, passed, render, skipped, warned
from coordinator.role_models import is_cloud_model

from . import context, crew_check, fit
from .config import ENV_NAMES, WorkerSettings, load_settings
from .paths import repo_folders

PROBE_TASK = "preflight-check"  # No task has this ID, so a valid token gets 404, never data.


def check_settings() -> tuple[WorkerSettings | None, Check]:
    try:
        settings = load_settings()
    except ValidationError as exc:
        # Names and reasons only: the input values could include the token.
        names = sorted({ENV_NAMES.get(str(e["loc"][0]), str(e["loc"][0])) for e in exc.errors() if e["loc"]})
        return None, failed("Settings", f"Missing or invalid: {', '.join(names)}.",
                            "Set them as in worker_node/README.md, or run with --app on a PC "
                            "set up with the worker app.")
    return settings, passed("Settings", f"Node {settings.node_id}; the worker token is set (not shown).")


async def check_coordinator(settings: WorkerSettings, http: httpx.AsyncClient) -> list[Check]:
    url = str(settings.coordinator_url).rstrip("/")
    try:
        about = await http.get(f"{url}/enroll/about", timeout=5)
        found = about.status_code == 200 and about.json().get("app") == "agent-coordinator"
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        return [failed("Coordinator", f"Could not reach {url} ({type(exc).__name__}).",
                       "Check that the coordinator is running, that Tailscale is on here and "
                       "there, and that COORDINATOR_HOST is its Tailscale IP."),
                skipped("Worker token", "Not checked: no coordinator.")]
    if not found:
        return [failed("Coordinator", f"{url} answered, but it is not the agent coordinator.",
                       "Check COORDINATOR_URL (address and port)."),
                skipped("Worker token", "Not checked: no coordinator.")]
    checks = [passed("Coordinator", f"Reached {url}.")]
    token = settings.worker_auth_token.get_secret_value()
    try:
        reply = await http.get(f"{url}/tasks/{PROBE_TASK}", timeout=5,
                               headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        return [*checks, warned("Worker token", f"Not checked ({type(exc).__name__}).")]
    if reply.status_code == 404:
        return [*checks, passed("Worker token", "The coordinator accepts it.")]
    if reply.status_code in (401, 403):
        return [*checks, failed("Worker token", "The coordinator refused it.",
                                "Copy WORKER_AUTH_TOKEN again from the coordinator, or pair this "
                                "PC again in the worker app.")]
    return [*checks, warned("Worker token", f"Unexpected answer (HTTP {reply.status_code}).")]


def _installed(models: list[dict], name: str) -> dict | None:
    for model in models:
        if model.get("name") in (name, f"{name}:latest"):
            return model
    return None


async def check_ollama(settings: WorkerSettings, http: httpx.AsyncClient,
                       vram_mb: int | None) -> list[Check]:
    url, name = str(settings.ollama_url).rstrip("/"), settings.default_model
    try:
        tags = await http.get(f"{url}/api/tags", timeout=5)
        tags.raise_for_status()
        models = tags.json().get("models") or []
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        return [failed("Ollama", f"Could not reach Ollama at {url} ({type(exc).__name__}).",
                       "Start Ollama (the tray app, or `ollama serve`) and check OLLAMA_URL."),
                skipped("Model", "Not checked: no Ollama."),
                skipped("Context window", "Not checked: no Ollama.")]
    try:
        version = (await http.get(f"{url}/api/version", timeout=5)).json().get("version", "?")
    except (httpx.HTTPError, ValueError, AttributeError):
        version = "?"
    checks = [passed("Ollama", f"Reached {url}, version {version}, {len(models)} model(s) installed.")]
    model = _installed(models, name)
    if is_cloud_model(name):
        checks.append(failed("Model", f"{name} is an Ollama cloud model; prompts would leave this PC.",
                             "Set OLLAMA_MODEL to a local model."))
    elif model is None:
        checks.append(failed("Model", f"{name} (OLLAMA_MODEL) is not installed.",
                             f"Run: ollama pull {name}"))
    else:
        checks.append(passed("Model", f"{name} is installed ({model.get('size', 0) // fit.MB:,} MB)."))
    checks.append(await _window(settings, http, url, model, vram_mb))
    return checks


async def _window(settings: WorkerSettings, http: httpx.AsyncClient, url: str,
                  model: dict | None, vram_mb: int | None) -> Check:
    n, name = settings.context_tokens, "Context window"
    if not n:
        if os.environ.get("OLLAMA_CONTEXT_LENGTH", "").strip():
            return passed(name, "Left to Ollama, whose OLLAMA_CONTEXT_LENGTH is set here.")
        return warned(name, "WORKER_CONTEXT_TOKENS is not set, so Ollama decides: about 4,096 tokens on "
                            "cards under 24 GB. Longer prompts are refused.",
                      f"Set WORKER_CONTEXT_TOKENS to {context.SUGGESTED}, or Context in tokens in the Worker app.")
    room = f"{n:,} tokens, about {context.prompt_room(n) * context.CHARS_PER_TOKEN:,} characters of prompt"
    if model is None or not vram_mb:
        why = "no model" if model is None else "graphics memory unknown"
        return passed(name, f"{room}. Memory fit not checked ({why}).")
    try:
        shown = await http.post(f"{url}/api/show", json={"model": model["name"]}, timeout=10)
        per_token = fit.kv_bytes_per_token(shown.json().get("model_info") or {})
    except (httpx.HTTPError, ValueError, AttributeError):
        per_token = None
    if per_token is None:
        return passed(name, f"{room}. Memory fit not checked (model details unavailable).")
    result = fit.estimate(model.get("size") or 0, per_token, n, vram_mb)
    if result.fits:
        return passed(name, f"{room}. About {result.needed_mb:,} of {vram_mb:,} MB graphics memory.")
    return warned(name, f"{model['name']} with {n:,} tokens needs about {result.needed_mb:,} MB, more than the {vram_mb:,} MB "
                        "card, so Ollama will run part of it on the CPU, much more slowly.",
                  f"Set WORKER_CONTEXT_TOKENS to {result.largest_window:,} or less, or use a smaller model."
                  if result.largest_window >= context.MIN_CONTEXT else "Use a smaller model.")


def check_repos(settings: WorkerSettings) -> list[Check]:
    if settings.repos_root is None:
        return [skipped("Repo tasks", "Off: WORKER_REPOS_ROOT is not set, so this PC takes no repo runs.")]
    repos = repo_folders(settings.repos_root)
    checks = [passed("Repo folder", f"{settings.repos_root} has {len(repos)} git repo(s): "
                                    f"{', '.join(repos[:8])}{' ...' if len(repos) > 8 else ''}.")
              if repos else
              warned("Repo folder", f"{settings.repos_root} has no git repositories in it.",
                     "Clone each repo the runs use into that folder, under its registered name.")]
    if not settings.allow_checks:
        return [*checks, warned("Repo tasks", "WORKER_ALLOW_CHECKS is off, so repo runs are not offered "
                                              "to this PC.", "Read 'Repo tasks' in worker_node/README.md first.")]
    missing = [tool for tool, found in (("git", shutil.which("git")),
                                        ("pytest", importlib.util.find_spec("pytest")),
                                        ("ruff", shutil.which("ruff") or importlib.util.find_spec("ruff")))
               if not found]
    if "git" in missing:
        return [*checks, failed("Repo tasks", "git is not installed or not on PATH.", "Install Git for Windows.")]
    if missing:
        return [*checks, warned("Repo tasks", f"{' and '.join(missing)} not found for this Python; "
                                              "checks that use them will fail.",
                                f"Run: {sys.executable} -m pip install {' '.join(missing)}")]
    return [*checks, passed("Repo tasks", "On: git, pytest and ruff are available.")]


def _vram_mb() -> int | None:
    from .profiler import _detect_gpus  # Runs nvidia-smi / rocm-smi; only needed here.
    sizes = [gpu.vram_mb for gpu in _detect_gpus() if gpu.vram_mb]
    return max(sizes) if sizes else None


async def run_checks(http: httpx.AsyncClient | None = None, vram_mb: int | None = None) -> list[Check]:
    settings, first = check_settings()
    if settings is None:
        return [first]
    own = http is None
    http = http or httpx.AsyncClient(trust_env=False)  # Like the worker: no system proxy.
    try:
        return [first, *await check_coordinator(settings, http),
                *await check_ollama(settings, http, vram_mb),
                *await crew_check.check(settings, http, vram_mb), *check_repos(settings)]
    finally:
        if own:
            await http.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that this PC is ready for a run.")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--app", action="store_true", help="use the worker app's saved settings")
    args = parser.parse_args(argv)
    if args.app:
        try:
            from worker_app.settings import Store
            os.environ.update(Store().environment())
        except (KeyError, OSError, ImportError) as exc:
            print(f"Could not read the worker app's settings ({type(exc).__name__}).", file=sys.stderr)
            return 2
    try:
        vram = _vram_mb()
    except Exception:  # Unknown memory only skips the fit estimate.
        vram = None
    checks = asyncio.run(run_checks(vram_mb=vram))
    print(render("Preflight for this PC", checks, args.json))
    return exit_code(checks)


if __name__ == "__main__":
    sys.exit(main())
