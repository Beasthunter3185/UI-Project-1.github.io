"""Hardware and local model summary sent to the coordinator at registration."""

import asyncio
import json
import platform
import subprocess
import sys

import psutil

from .runner import Runner, RunnerError
from .schemas import GpuInfo, HardwareProfile


_DISPLAY_CLASS = (r"SYSTEM\CurrentControlSet\Control\Class"
                  r"\{4d36e968-e325-11ce-bfc1-08002be10318}")


def _run(command: list[str]) -> str:
    return subprocess.run(command, capture_output=True, text=True, timeout=10,
                          check=True).stdout


def _nvidia_gpus() -> list[GpuInfo]:
    output = _run(["nvidia-smi", "--query-gpu=name,memory.total",
                   "--format=csv,noheader,nounits"])
    rows = (line.rsplit(",", 1) for line in output.splitlines() if line.strip())
    return [GpuInfo(name=name.strip(), vram_mb=int(vram)) for name, vram in rows]


def _rocm_gpus() -> list[GpuInfo]:
    """AMD on Linux."""
    output = _run(["rocm-smi", "--showmeminfo", "vram", "--showproductname", "--json"])
    return [GpuInfo(name=card.get("Card series") or key,
                    vram_mb=int(card["VRAM Total Memory (B)"]) // 1024**2)
            for key, card in json.loads(output).items() if key.startswith("card")]


def _windows_gpus() -> list[GpuInfo]:
    """Any vendor, from the display driver's registry entry (no tool needed)."""
    if sys.platform != "win32":
        return []
    import winreg

    gpus = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    name = winreg.QueryValueEx(key, "DriverDesc")[0]
                    size = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]
            except OSError:  # Protected subkeys and virtual adapters.
                continue
            if isinstance(size, bytes):
                size = int.from_bytes(size, "little")
            gpus.append(GpuInfo(name=name, vram_mb=size // 1024**2))
    return gpus


def _detect_gpus() -> list[GpuInfo]:
    """Merge every source that works; an empty list means unknown (vram_mb null)."""
    found: dict[str, GpuInfo] = {}
    for source in (_nvidia_gpus, _rocm_gpus, _windows_gpus):
        try:
            gpus = source()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError,
                TypeError, AttributeError):
            continue
        # Earlier sources win, but identical cards from one source are all kept.
        known = {gpu.name for gpu in found.values()}
        for index, gpu in enumerate(gpus):
            if gpu.name not in known and gpu.vram_mb > 0:
                found[f"{source.__name__}:{index}"] = gpu
    return list(found.values())


def _hardware() -> HardwareProfile:
    return HardwareProfile(
        hostname=platform.node(),
        os=f"{platform.system()} {platform.release()}",
        cpu=platform.processor() or platform.machine(),
        physical_cores=psutil.cpu_count(logical=False),
        logical_cores=psutil.cpu_count(),
        ram_gb=round(psutil.virtual_memory().total / 1024**3, 1),
        gpus=_detect_gpus(),
    )


async def build_profile(runner: Runner) -> HardwareProfile:
    profile = await asyncio.to_thread(_hardware)
    try:
        profile.local_models = await runner.list_models()
    except RunnerError:
        pass  # Ollama may start later; no tasks are claimed until it answers.
    return profile
