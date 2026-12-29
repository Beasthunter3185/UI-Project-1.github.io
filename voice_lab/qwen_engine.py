"""Qwen3-TTS behind the same interface as engine.py. It keeps far more of a sample's acting than Pocket TTS, but needs
an NVIDIA card. It has no voices of its own: it always speaks like a sample, and needs that sample's exact words."""

import json
import sys
import tempfile
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .store import Store, Tuning

MODELS = {"large": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "small": "Qwen/Qwen3-TTS-12Hz-0.6B-Base"}
MAX_TEXT, MAX_FRAMES = 1000, 1200  # 12.5 frames are one second, so a runaway answer ends after 96 seconds.
SEED = 7
CHUNK = 4  # Frames per piece: about a third of a second. Smaller starts sooner and costs more work.


def load_model(size: str):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("PyTorch finds no NVIDIA card here. See 'The larger voice' in docs/voice.md.")
    from faster_qwen3_tts import FasterQwen3TTS
    # Cards before the RTX 30 series have no fast bfloat16; the laptop's has.
    model = FasterQwen3TTS.from_pretrained(MODELS[size], device="cuda", dtype=torch.bfloat16)
    model.warmup()
    return model


def _same_start() -> None:
    """The model draws its delivery by chance. The same start for every take keeps one answer in one mood."""
    if torch := sys.modules.get("torch"):
        torch.manual_seed(SEED)


class QwenEngine:
    builtin: list[str] = []
    rate, can_clone, needs_text = 24000, True, True
    defaults = {"temperature": 0.9, "steps": None}  # None: this model has no such setting.

    def __init__(self, store: Store, language: str = "english", size: str = "large", load=load_model, **generate):
        self.store, self.language, self.name = store, language.capitalize(), f"qwen3-tts-{size}"
        self.sample: dict | None = None  # The last recording, as the model sees it. In memory until it is saved.
        self._states: dict[str, dict] = {}
        self._generate = generate
        self._lock = threading.Lock()
        # The page's server uses a new thread per request. What the model prepared on the card belongs to one thread.
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="voice")
        self.model = self._run(load, size)

    def _run(self, work, *args):
        return self._thread.submit(work, *args).result()

    def learn(self, wav: bytes, text: str = "") -> None:
        text = " ".join(text.split())
        if not text:
            raise ValueError("write down what is said in the sample first, word for word")
        if len(text) > MAX_TEXT:
            raise ValueError("the words of the sample are too long")
        with self._lock:
            self.sample = self._run(self._learn, wav, text)

    def _learn(self, wav: bytes, text: str) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.wav"
            path.write_bytes(wav)
            # The added silence keeps the sample's last sound out of the first word that is spoken.
            sound = self.model._load_ref_audio_with_silence(path)
        item = self.model.model.create_voice_clone_prompt(ref_audio=sound, ref_text=text)[0]
        return {"text": text, "code": item.ref_code, "speaker": item.ref_spk_embedding}

    def _state(self, source: str) -> dict:
        if source.startswith("saved:"):
            if source not in self._states:
                self._states[source] = self._run(self._load, self.store.state_file(source[6:]))
            return self._states[source]
        if source not in ("sample", ""):
            raise ValueError("there is no such voice")
        if self.sample is None:
            raise ValueError("this model has no voices of its own: record or choose a sample first")
        return self.sample

    def speak(self, source: str, text: str, tuning: Tuning) -> Iterator[bytes]:
        """16-bit mono sound, piece by piece as it is made."""
        with self._lock:
            voice = self._state(source)
            import numpy as np
            prompt = {"ref_code": [voice["code"]], "ref_spk_embedding": [voice["speaker"]],
                      "x_vector_only_mode": [False], "icl_mode": [True]}
            self._run(_same_start)
            pieces = self.model.generate_voice_clone_streaming(
                text=text[:MAX_TEXT], language=self.language, ref_text=voice["text"], voice_clone_prompt=prompt,
                temperature=max(tuning.temperature, 0.05), chunk_size=CHUNK, max_new_tokens=MAX_FRAMES, **self._generate)
            try:
                while (piece := self._run(next, pieces, None)) is not None:
                    yield (np.clip(piece[0], -1, 1) * 32767).astype("<i2").tobytes()
            finally:
                self._run(pieces.close)  # The listener left: do not finish the sentence for nobody.

    def export(self, path: Path) -> None:
        from safetensors.torch import save_file
        with self._lock:
            tensors = {k: self.sample[k].detach().cpu().contiguous() for k in ("code", "speaker")}
            save_file(tensors, path, metadata={"text": json.dumps(self.sample["text"])})

    def _load(self, path: Path) -> dict:
        from safetensors import safe_open
        with safe_open(path, framework="pt") as file:
            found = {k: file.get_tensor(k).to(self.model.device) for k in ("code", "speaker")}
            return {**found, "text": json.loads(file.metadata()["text"])}

    def forget(self, name: str) -> None:
        self._states.pop(f"saved:{name}", None)
