"""Saved voices: one folder each, on this PC only. voice.json holds the settings, voice.safetensors what the
model learned from a sample. The recording file is never kept. For Qwen, what it learned includes a compressed copy of
the sample's sound and its words: without them the acting is lost."""

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
Effect = Literal["none", "radio", "robot"]


class Tuning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature: float = Field(default=0.3, ge=0.0, le=1.0)  # Low is steady, high is lively and less reliable.
    steps: int = Field(default=1, ge=1, le=8)                # More can sound cleaner and takes longer.
    pitch: float = Field(default=1.0, ge=0.75, le=1.3)       # Applied while playing: lower is deeper and slower.
    effect: Effect = "none"                                  # Applied while playing.


class Voice(BaseModel):
    name: str
    source: str  # A built-in voice's name, or "sample".
    tuning: Tuning
    allowed: bool  # For a sample: the operator said that they may use this voice.
    engine: str
    created_at: float


def default_root() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "AgentVoice" / "voices"


class Store:
    def __init__(self, root: Path):
        self.root = root

    def _folder(self, name: str) -> Path:
        if not _NAME.fullmatch(name):
            raise ValueError("a name may have only lower case letters, digits, - and _, at most 40")
        return self.root / name

    def all(self) -> list[Voice]:
        found = []
        for path in sorted(self.root.glob("*/voice.json")):
            try:
                found.append(Voice.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue  # A half-written or foreign folder is not a voice.
        return found

    def state_file(self, name: str) -> Path:
        return self._folder(name) / "voice.safetensors"

    def save(self, voice: Voice, export) -> None:
        """export(path) writes the learned state; None for a built-in voice."""
        folder = self._folder(voice.name)
        if (folder / "voice.json").exists():
            raise ValueError(f"there is already a voice called {voice.name}, perhaps for the other voice model")
        folder.mkdir(parents=True, exist_ok=True)
        if export:
            export(folder / "voice.safetensors")
        (folder / "voice.json").write_text(json.dumps(voice.model_dump(), indent=1), encoding="utf-8")

    def remove(self, name: str) -> None:
        folder = self._folder(name)
        if not (folder / "voice.json").is_file():
            raise ValueError("there is no such voice")
        shutil.rmtree(folder)


def new_voice(name: str, source: str, tuning: Tuning, allowed: bool, engine: str) -> Voice:
    if source == "sample" and not allowed:
        raise ValueError("say first that this is your own voice, or that you may use it")
    return Voice(name=name, source=source, tuning=tuning, allowed=allowed, engine=engine, created_at=time.time())
