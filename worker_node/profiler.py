"""Hardware and local model summary sent to the coordinator at registration."""

import asyncio
import platform
import subprocess

import psutil

from .runner import Runner, RunnerError
from .schemas import GpuInfo, HardwareProfile


def _nvidia_gpus() -> list[GpuInfo]:
    # Only NVIDIA GPUs are detected; other vendors report an empty list.
    command = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]
    try:
        output = subprocess.run(command, capture_output=True, text=True, timeout=10,
                                check=True).stdout
        rows = (line.rsplit(",", 1) for line in output.splitlines() if line.strip())
        return [GpuInfo(name=name.strip(), vram_mb=int(vram)) for name, vram in rows]
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def _hardware() -> HardwareProfile:
    return HardwareProfile(
        hostname=platform.node(),
        os=f"{platform.system()} {platform.release()}",
        cpu=platform.processor() or platform.machine(),
        physical_cores=psutil.cpu_count(logical=False),
        logical_cores=psutil.cpu_count(),
        ram_gb=round(psutil.virtual_memory().total / 1024**3, 1),
        gpus=_nvidia_gpus(),
    )


async def build_profile(runner: Runner) -> HardwareProfile:
    profile = await asyncio.to_thread(_hardware)
    try:
        profile.local_models = await runner.list_models()
    except RunnerError:
        pass  # Ollama may start later; no tasks are claimed until it answers.
    return profile
