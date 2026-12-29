"""What the owner chose on this PC, and the PC's token. Both stay in the owner's own folder."""

import json
import os
import platform
import re
import secrets
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from worker_node.config import ENV_NAMES, WorkerSettings

from . import voice_setup, windows


def _own_name() -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", platform.node()).strip("-._").lower()
    return name[:64] or "my-pc"


class Choices(BaseModel):
    model_config = ConfigDict(extra="ignore")

    coordinator_url: str = ""
    node_id: str = Field(default_factory=_own_name)
    ollama_url: str = "http://127.0.0.1:11434"
    default_model: str = ""
    context_tokens: str = ""  # Empty: Ollama's own setting. The worker checks the number.
    repos_root: str = ""
    allow_checks: bool = False
    hours: str = ""
    pause_on_battery: bool = True
    yield_gpu: bool = True
    paused: bool = False
    folders: dict[str, str] = Field(default_factory=dict)  # What the assistant may read (folder_setup.py): name, path.
    apps: dict[str, dict] = Field(default_factory=dict)  # Which apps the assistant may start (app_setup.py): repo, {command, port}.
    projects: dict[str, dict] = Field(default_factory=dict)  # A repo's own install and test commands (project_setup.py): repo, Project.
    voice: str = ""  # The saved voice that speaks on this PC (voice_setup.py). Empty: none.
    ears: bool = False  # Turns speech from the live mode into words here.
    request_id: str = ""  # An open question to the coordinator (pairing.py).
    paired: bool = False


class Store:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or Path(os.environ["LOCALAPPDATA"]) / windows.NAME
        self.folder.mkdir(parents=True, exist_ok=True)
        self._file, self._token = self.folder / "settings.json", self.folder / "token.bin"
        self.tools_file, self._tool_keys = self.folder / "tools.json", self.folder / "tool-keys.bin"
        try:
            self.choices = Choices.model_validate_json(self._file.read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            self.choices = Choices()

    def save(self, **changes) -> None:
        """Checked as the worker itself will check them, so a bad value never gets stored."""
        new = Choices(**{**self.choices.model_dump(), **changes})
        if new.coordinator_url:
            self._worker_settings(new)
        temp = self._file.with_suffix(".tmp")
        temp.write_text(json.dumps(new.model_dump(), indent=2), encoding="utf-8")
        temp.replace(self._file)
        self.choices = new

    def _values(self, c: Choices) -> dict:
        return {"coordinator_url": c.coordinator_url, "node_id": c.node_id, "ollama_url": c.ollama_url,
                "default_model": c.default_model, "context_tokens": c.context_tokens, "repos_root": c.repos_root,
                "allow_checks": c.allow_checks and "1", "hours": c.hours,
                "pause_on_battery": c.pause_on_battery and "1", "yield_gpu": c.yield_gpu and "1",
                "voice_mb": voice_setup.memory_mb(c.voice) if c.voice else 0, "output_dir": str(self.folder / "output"), "tools_file": str(self.tools_file),
                "crew_file": str(self.folder / "crew.json"),
                "apps": json.dumps(c.apps) if c.apps else "",
                "projects": json.dumps(c.projects) if c.projects else "",
                # One that is gone (a drive not plugged in) must not keep the worker from starting.
                "folders": json.dumps(kept) if (kept := {n: p for n, p in c.folders.items() if Path(p).is_dir()}) else ""}

    def _worker_settings(self, c: Choices) -> WorkerSettings:
        try:
            return WorkerSettings(worker_auth_token="x", **{k: v for k, v in self._values(c).items() if v})
        except ValidationError as exc:
            first = exc.errors()[0]
            name = str(first["loc"][0]).replace("_", " ") if first["loc"] else "settings"
            raise ValueError(f"{name}: {first['msg'].removeprefix('Value error, ')}") from exc

    def new_token(self) -> str:
        token = secrets.token_urlsafe(32)
        self._token.write_bytes(windows.protect(token.encode()))
        return token

    def token(self) -> str | None:
        try:
            return windows.unprotect(self._token.read_bytes()).decode()
        except OSError:
            return None

    def tool_keys(self) -> dict[str, str]:
        """Tool id: key (tool_setup.py)."""
        try:
            return json.loads(windows.unprotect(self._tool_keys.read_bytes()))
        except (OSError, ValueError):
            return {}

    def save_tool_keys(self, keys: dict[str, str]) -> None:
        if keys:
            self._tool_keys.write_bytes(windows.protect(json.dumps(keys).encode()))
        else:
            self._tool_keys.unlink(missing_ok=True)

    def forget(self) -> None:
        for file in (self._token, self.tools_file, self._tool_keys):
            file.unlink(missing_ok=True)
        self._file.unlink(missing_ok=True)
        self.choices = Choices()

    def environment(self) -> dict[str, str]:
        """For the worker process: this PC's normal environment plus its settings."""
        env = {k: v for k, v in os.environ.items() if k not in ENV_NAMES.values()}
        values = {**self._values(self.choices), "worker_auth_token": self.token(),
                  "tool_keys": json.dumps(keys) if (keys := self.tool_keys()) else None}
        return env | {ENV_NAMES[k]: str(v) for k, v in values.items() if v}
