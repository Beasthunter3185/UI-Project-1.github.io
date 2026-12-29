"""Environment configuration. The token is a SecretStr so it is never logged."""

import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel, Field, HttpUrl, SecretStr, field_validator, model_validator

from coordinator.models import HEARTBEAT_SECONDS, LEASE_TTL_SECONDS

DEFAULT_OUTPUT_DIR = Path(__file__).with_name("output")


class WorkerSettings(BaseModel):
    coordinator_url: HttpUrl
    worker_auth_token: SecretStr = Field(min_length=1)
    # Goes into URL paths, so only safe characters are accepted.
    node_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    ollama_url: HttpUrl = HttpUrl("http://127.0.0.1:11434")
    default_model: str = Field(default="llama3.2", min_length=1, max_length=200)
    # Tokens the model can hold: prompt and answer together. None: Ollama's own setting.
    context_tokens: int | None = Field(default=None, ge=2048, le=1_048_576)
    backend: str = Field(default="ollama", min_length=1, max_length=40)
    upload_retry_seconds: float = Field(default=2, ge=0)
    generate_attempts: int = Field(default=3, ge=1, le=5)
    generate_retry_seconds: float = Field(default=2, ge=0, le=30)
    heartbeat_seconds: float = Field(default=HEARTBEAT_SECONDS, gt=0)
    # May be shortened, but never outlive the coordinator's own lease.
    lease_ttl_seconds: float = Field(default=LEASE_TTL_SECONDS, gt=0, le=LEASE_TTL_SECONDS)
    idle_poll_seconds: float = Field(default=5, gt=0)
    output_dir: Path = DEFAULT_OUTPUT_DIR
    # Repo tasks need both: a folder whose subfolders are the repos, and permission to run
    # checks, which execute code a model wrote (checks.py).
    repos_root: Path | None = None
    allow_checks: bool = False
    # Tools (tools.py): the owner's list, and its keys as a JSON object {tool id: key}.
    tools_file: Path | None = None
    tool_keys: SecretStr | None = None
    # Which local model does what (crew.py). No such file: one model does everything.
    crew_file: Path | None = None
    # Folders the assistant may read (desk_trees.py), as a JSON object {name: full path}.
    folders: str | None = None
    # Apps the assistant may start (apps.py), as a JSON object {repo folder: {command, port}}.
    apps: str | None = None
    # A repo's own install and test commands (projects.py), as a JSON object {repo folder: Project}.
    projects: str | None = None
    # When to leave new work alone (load.py). Off unless set, as in Worker.exe.
    hours: str | None = None  # "22-7": from 22:00 until 07:00.
    pause_on_battery: bool = False
    yield_gpu: bool = False
    voice_mb: int = Field(default=0, ge=0)  # Graphics memory of this PC's own voice: not a sign of being busy.

    def tool_keys_by_id(self) -> dict[str, str]:
        found = json.loads(self.tool_keys.get_secret_value()) if self.tool_keys else {}
        return {str(k): str(v) for k, v in found.items()}

    def folders_by_name(self) -> dict[str, Path]:
        return {name: Path(path) for name, path in json.loads(self.folders or "{}").items()}

    @field_validator("folders")
    @classmethod
    def allowed_folders(cls, value):
        from .desk_trees import check  # Lazy: that module needs this package's git code.
        try:
            for name, path in json.loads(value or "{}").items():
                check(name, Path(path))
        except (AttributeError, TypeError):
            raise ValueError("must be a JSON object of names and paths") from None
        return value

    @field_validator("apps")
    @classmethod
    def known_apps(cls, value):
        from .apps import parse  # Lazy, as above.
        try:
            parse(value)
        except (AttributeError, TypeError, ValueError):
            raise ValueError("must be a JSON object of repo folders, each with a command and a port") from None
        return value

    @field_validator("projects")
    @classmethod
    def known_projects(cls, value):
        from .projects import parse  # Lazy, as above.
        try:
            parse(value)
        except (AttributeError, TypeError, ValueError):
            raise ValueError("must be a JSON object of repo folders, each with its commands") from None
        return value

    @field_validator("tool_keys")
    @classmethod
    def json_object(cls, value):
        try:
            fits = value is None or isinstance(json.loads(value.get_secret_value()), dict)
        except ValueError:
            fits = False
        if not fits:
            raise ValueError("must be a JSON object")
        return value

    @field_validator("hours")
    @classmethod
    def two_hours(cls, value):
        parts = (value or "0-1").split("-")
        if len(parts) != 2 or not all(p.isdigit() and int(p) <= 24 for p in parts) or parts[0] == parts[1]:
            raise ValueError("must look like 22-7")
        return value

    @field_validator("repos_root")
    @classmethod
    def real_folder(cls, value):
        if value is not None and not (value.is_absolute() and value.is_dir()):
            raise ValueError("must be the full path of an existing folder")
        return value and value.resolve()

    @model_validator(mode="after")
    def heartbeat_fits_lease(self):
        if self.heartbeat_seconds >= self.lease_ttl_seconds:
            raise ValueError("HEARTBEAT_SECONDS must be shorter than LEASE_TTL_SECONDS")
        if self.allow_checks and sys.version_info < (3, 12):
            raise ValueError("WORKER_ALLOW_CHECKS needs Python 3.12 or newer (link checks)")
        return self


ENV_NAMES = {
    "coordinator_url": "COORDINATOR_URL",
    "worker_auth_token": "WORKER_AUTH_TOKEN",
    "node_id": "NODE_ID",
    "ollama_url": "OLLAMA_URL",
    "default_model": "OLLAMA_MODEL",
    "context_tokens": "WORKER_CONTEXT_TOKENS",
    "backend": "WORKER_BACKEND",
    "heartbeat_seconds": "HEARTBEAT_SECONDS",
    "lease_ttl_seconds": "LEASE_TTL_SECONDS",
    "repos_root": "WORKER_REPOS_ROOT",
    "allow_checks": "WORKER_ALLOW_CHECKS",
    "output_dir": "WORKER_OUTPUT_DIR",
    "hours": "WORKER_HOURS",
    "pause_on_battery": "WORKER_PAUSE_ON_BATTERY",
    "yield_gpu": "WORKER_YIELD_GPU",
    "voice_mb": "WORKER_VOICE_MB",
    "tools_file": "WORKER_TOOLS_FILE",
    "tool_keys": "WORKER_TOOL_KEYS",
    "crew_file": "WORKER_CREW_FILE",
    "folders": "WORKER_FOLDERS",
    "apps": "WORKER_APPS",
    "projects": "WORKER_PROJECTS",
}


def load_settings() -> WorkerSettings:
    values = {name: os.environ.get(env, "").strip() for name, env in ENV_NAMES.items()}
    # Unset and blank both fall back to the default (or fail if required).
    return WorkerSettings(**{name: value for name, value in values.items() if value})
