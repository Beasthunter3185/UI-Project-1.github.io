"""The Voice section of the panel: which saved voice speaks on this PC, and whether it listens. Chosen here, and only here.

The voice programs live in environments of their own, made as docs/voice.md says. Everything in a command is fixed or
comes from the folder of saved voices; nothing comes from the coordinator.
"""

import json
import os
import re
from pathlib import Path

from .voice import VoicePart

# engine: (environment, --model, rank, graphics memory it needs in MB)
ENGINES = {"qwen3-tts-large": ("qwen", "qwen", 5900), "qwen3-tts-small": ("qwen", "qwen-small", 3600),
           "pocket-tts": ("env", "pocket", 0)}
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
APP = Path(__file__).resolve().parents[1]


def home() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "AgentVoice"


def python(environment: str) -> Path:
    folder = home() / environment
    return folder / "Scripts" / "python.exe" if os.name == "nt" else folder / "bin" / "python"


def voices() -> list[dict]:
    """The saved voices, and whether this PC has the program for each."""
    found = []
    for path in sorted((home() / "voices").glob("*/voice.json")):
        try:
            voice = json.loads(path.read_text(encoding="utf-8"))
            name, engine = voice["name"], voice["engine"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(name, str) and _NAME.fullmatch(name) and engine in ENGINES:
            found.append({"name": name, "engine": engine, "ready": python(ENGINES[engine][0]).is_file()})
    return found


def link_address(coordinator_url: str, node_id: str) -> str:
    return re.sub(r"^http", "ws", coordinator_url.rstrip("/"), count=1) + f"/voice/link/{node_id}"


class VoiceSetup:
    def __init__(self, store, changed):
        """changed(): the worker has to know how much graphics memory the voice takes."""
        self._store, self._changed = store, changed
        self.mouth = VoicePart("mouth", self._mouth, self._address, APP)
        self.ears = VoicePart("ears", self._ears, self._address, APP)

    def _address(self) -> tuple[str, str] | None:
        c, token = self._store.choices, self._store.token()
        return (link_address(c.coordinator_url, c.node_id), token) if c.paired and token else None

    def _mouth(self) -> list[str] | None:
        chosen = next((v for v in voices() if v["name"] == self._store.choices.voice and v["ready"]), None)
        if chosen is None:
            return None
        environment, model, _ = ENGINES[chosen["engine"]]
        return [str(python(environment)), "-m", "voice_lab.mouth", "--model", model, "--voice", chosen["name"]]

    def _ears(self) -> list[str] | None:
        return [str(python("ears")), "-m", "voice_lab.ears"] if self._store.choices.ears and python("ears").is_file() else None

    def start(self) -> None:
        self.mouth.update()
        self.ears.update()

    def close(self) -> None:
        self.mouth.close()
        self.ears.close()

    def state(self) -> dict:
        return {"voices": voices(), "voice": self._store.choices.voice, "ready": self.mouth.ready, "text": self.mouth.text,
                "ears": {"on": self._store.choices.ears, "there": python("ears").is_file(), "ready": self.ears.ready, "text": self.ears.text}}

    def actions(self) -> dict:
        return {"/voice/speak": self._speak, "/voice/hear": self._hear}

    def _hear(self, values: dict) -> None:
        if values.get("on") is True and not python("ears").is_file():
            raise ValueError("The program that listens is not set up on this PC. docs/voice.md says how.")
        self._store.save(ears=values.get("on") is True)
        self.ears.update()

    def _speak(self, values: dict) -> None:
        name = str(values.get("voice") or "")
        if name and not any(v["name"] == name and v["ready"] for v in voices()):
            raise ValueError("This voice cannot speak here. docs/voice.md says how to set it up.")
        self._store.save(voice=name)
        self.mouth.update()
        self._changed()


def memory_mb(name: str) -> int:
    """Graphics memory the chosen voice keeps, so that the worker does not take it for a game."""
    return next((ENGINES[v["engine"]][2] for v in voices() if v["name"] == name and v["ready"]), 0)
