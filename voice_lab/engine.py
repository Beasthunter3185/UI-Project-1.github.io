"""Pocket TTS behind a small interface. The model is not thread-safe, so one sentence is spoken at a time."""

import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

from .store import Store, Tuning

MAX_TEXT = 1000


class Engine:
    name, needs_text = "pocket-tts", False
    defaults = {"temperature": 0.3, "steps": 1}

    def __init__(self, store: Store, language: str = "english"):
        from pocket_tts import TTSModel  # Large, so only here.
        from pocket_tts.utils.utils import _ORIGINS_OF_PREDEFINED_VOICES

        self.store, self.language = store, language
        self.builtin = sorted(_ORIGINS_OF_PREDEFINED_VOICES)
        self.model = TTSModel.load_model(language=language)
        self.sample = None  # The last recording, as the model sees it. In memory until it is saved.
        self._states: dict[str, object] = {}
        self._lock = threading.Lock()

    @property
    def rate(self) -> int:
        return self.model.sample_rate

    @property
    def can_clone(self) -> bool:
        """False when the terms on the model's page were not accepted: then a smaller download is used."""
        return self.model.has_voice_cloning

    def learn(self, wav: bytes, text: str = "") -> None:
        with self._lock, tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.wav"
            path.write_bytes(wav)
            self.sample = self.model.get_state_for_audio_prompt(path, truncate=True)

    def _state(self, source: str):
        if source == "sample":
            if self.sample is None:
                raise ValueError("record or choose a sample first")
            return self.sample
        if source not in self._states:
            if source.startswith("saved:"):
                found = self.model.get_state_for_audio_prompt(self.store.state_file(source[6:]))
            elif source in self.builtin:
                found = self.model.get_state_for_audio_prompt(source)
            else:
                raise ValueError("there is no such voice")
            self._states[source] = found
        return self._states[source]

    def speak(self, source: str, text: str, tuning: Tuning) -> Iterator[bytes]:
        """16-bit mono sound, piece by piece as it is made."""
        stop = threading.Event()
        with self._lock:
            state = self._state(source)
            self.model.temp, self.model.sampler_decode_steps = tuning.temperature, tuning.steps
            pieces = self.model.generate_audio_stream(state, text[:MAX_TEXT], stop=stop)
            try:
                for piece in pieces:
                    yield (piece.clamp(-1, 1) * 32767).short().cpu().numpy().tobytes()
            finally:
                stop.set()  # The listener left: do not finish the sentence for nobody.
                pieces.close()

    def export(self, path: Path) -> None:
        from pocket_tts import export_model_state
        with self._lock:
            export_model_state(self.sample, path)

    def forget(self, name: str) -> None:
        self._states.pop(f"saved:{name}", None)
