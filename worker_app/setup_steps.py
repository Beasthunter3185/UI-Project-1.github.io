"""What this PC still needs, and the fixed set of things the panel can install or download."""

import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import httpx

from . import pairing
from .windows import NO_WINDOW

# Microsoft's own installer tool fetches these and checks each download's fingerprint.
PROGRAMS = {"tailscale": ("Tailscale", "Tailscale.Tailscale"), "ollama": ("Ollama", "Ollama.Ollama"),
            "git": ("Git", "Git.Git")}
# (graphics memory needed in MB, model, size): the largest that fits is suggested.
MODELS = [(11_000, "qwen2.5-coder:14b", "9 GB"), (6_500, "qwen2.5-coder:7b", "4.7 GB"),
          (0, "llama3.2:3b", "2 GB")]
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,120}(:[A-Za-z0-9._-]{1,60})?")


def suggested(vram_mb: int | None) -> dict:
    name, size = next((m, s) for need, m, s in MODELS if (vram_mb or 0) >= need)
    return {"name": name, "size": size}


def models(ollama_url: str) -> list[str] | None:
    """Installed models that run here, or None if Ollama does not answer."""
    try:
        found = httpx.get(ollama_url.rstrip("/") + "/api/tags", timeout=3, trust_env=False).json()["models"]
        return sorted(m["name"] for m in found if not re.search(r"[:-]cloud$", m["name"]) and "embed" not in m["name"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def installed(program: str) -> bool:
    if program == "tailscale":
        return pairing.TAILSCALE.is_file()
    if shutil.which(program):
        return True
    import os  # A program installed just now is not on this process's PATH yet.
    places = {"git": [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/cmd/git.exe"],
              "ollama": [Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe"]}
    return any(p.is_file() for p in places[program])


class Work:
    """One installation or download at a time, in the background."""

    def __init__(self):
        self.text, self.running, self._lock = "", False, threading.Lock()

    def _run(self, job, *args) -> None:
        with self._lock:
            if self.running:
                raise ValueError("something is already being installed")
            self.running = True

        def go():
            try:
                self.text = job(*args)
            except Exception as exc:
                self.text = f"That did not work: {str(exc)[:200] or type(exc).__name__}"
            self.running = False

        threading.Thread(target=go, daemon=True).start()

    def install(self, program: str) -> None:
        if program not in PROGRAMS:
            raise ValueError("unknown program")
        self._run(self._winget, program)

    def _winget(self, program: str) -> str:
        name, package = PROGRAMS[program]
        self.text = f"Installing {name}. Windows may ask for permission."
        done = subprocess.run(["winget", "install", "--id", package, "-e", "--source", "winget",
                               "--accept-source-agreements", "--accept-package-agreements"],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=1800, creationflags=NO_WINDOW)
        if not installed(program):
            raise RuntimeError(f"{name} was not installed (code {done.returncode & 0xFFFFFFFF:#x})")
        return f"{name} is installed." + (" Open it and sign in with your account." if program == "tailscale" else "")

    def pull(self, ollama_url: str, model: str) -> None:
        if not _MODEL.fullmatch(model) or model.endswith(("-cloud", ":cloud")):
            raise ValueError("not a model name that can be downloaded")
        self._run(self._pull, ollama_url, model)

    def _pull(self, ollama_url: str, model: str) -> str:
        self.text = f"Downloading {model}."
        with httpx.stream("POST", ollama_url.rstrip("/") + "/api/pull", json={"model": model},
                          timeout=httpx.Timeout(300, connect=5), trust_env=False) as reply:
            for line in reply.iter_lines():
                step = json.loads(line) if line else {}
                if step.get("error"):
                    raise RuntimeError(step["error"])
                if step.get("total"):
                    self.text = f"Downloading {model}: {100 * step.get('completed', 0) // step['total']}%"
        return f"{model} is ready."
