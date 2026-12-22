"""How busy a PC is right now, sent with each heartbeat. Only the latest values are kept.

For display. The PC itself decides not to take a task while it is busy (worker_node/load.py).
"""

import json

from pydantic import BaseModel, ConfigDict, Field


class Load(BaseModel):
    model_config = ConfigDict(extra="ignore")  # A newer worker may send more.

    gpu_total_mb: int | None = Field(default=None, ge=0)
    gpu_other_mb: int | None = Field(default=None, ge=0)  # Used by programs other than Ollama.
    cpu_percent: float | None = Field(default=None, ge=0, le=100)
    ram_free_mb: int | None = Field(default=None, ge=0)
    disk_free_gb: float | None = Field(default=None, ge=0)
    on_battery: bool | None = None
    waiting: str | None = Field(default=None, max_length=120)  # Why it takes no new work now.


def save(conn, node_id: str, load: Load | None) -> None:
    if load is not None:
        conn.execute("UPDATE nodes SET load = ? WHERE node_id = ?", (load.model_dump_json(), node_id))


def read(text: str | None) -> Load | None:
    return Load(**json.loads(text)) if text else None
