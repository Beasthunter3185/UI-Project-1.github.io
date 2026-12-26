"""Will a model and its context window fit in graphics memory? Pure estimates, for preflight.

Ollama keeps, for every token of the window, a key and a value per layer (the "KV cache").
Its size comes from the model's own description (`/api/show` model_info). Counted at 16 bits,
which is what Ollama uses unless the PC opts into a smaller cache, so this errs high.
"""

from pydantic import BaseModel

MB = 1024**2
OVERHEAD_MB = 768  # Ollama's own buffers, measured loosely; better to warn early.


class Fit(BaseModel):
    needed_mb: int
    vram_mb: int
    largest_window: int  # Biggest context_tokens (a multiple of 1,024) that still fits, 0 if none.

    @property
    def fits(self) -> bool:
        return self.needed_mb <= self.vram_mb


def kv_bytes_per_token(model_info: dict) -> int | None:
    """Bytes of KV cache per token of context, or None if the description lacks the numbers."""
    arch = model_info.get("general.architecture")
    if not isinstance(arch, str):
        return None

    def number(name: str) -> int | None:
        value = model_info.get(f"{arch}.{name}")
        if isinstance(value, list):  # Some models give one value per layer.
            value = max(value, default=None)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

    layers, heads = number("block_count"), number("attention.head_count")
    kv_heads = number("attention.head_count_kv") or heads
    width = number("embedding_length")
    key = number("attention.key_length") or (width // heads if width and heads else None)
    value = number("attention.value_length") or key
    if not (layers and kv_heads and key and value):
        return None
    return layers * kv_heads * (key + value) * 2


def estimate(model_bytes: int, per_token: int, context_tokens: int, vram_mb: int) -> Fit:
    needed = model_bytes // MB + per_token * context_tokens // MB + OVERHEAD_MB
    spare = (vram_mb - OVERHEAD_MB) * MB - model_bytes
    largest = max(0, spare // per_token // 1024 * 1024) if per_token else 0
    return Fit(needed_mb=needed, vram_mb=vram_mb, largest_window=largest)
