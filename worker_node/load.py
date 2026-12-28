"""How busy this PC is, and whether it should leave new work alone for now.

Graphics memory comes from Windows' own counters, which cover every brand of card. What Ollama
itself uses does not count as busy. Anything that cannot be measured is None and never blocks work.
"""

import ctypes
import shutil
import sys
from datetime import datetime
from pathlib import Path

import psutil

from coordinator.node_load import Load

_COUNTER = r"\GPU Adapter Memory(*)\Dedicated Usage"
_LARGE, _MORE_DATA = 0x00000400, 0x800007D2  # PDH_FMT_LARGE, PDH_MORE_DATA


def gpu_used_mb() -> int | None:
    """Graphics memory in use on all cards together, by any program."""
    if sys.platform != "win32":
        return None

    class Value(ctypes.Structure):
        _fields_ = [("status", ctypes.c_ulong), ("value", ctypes.c_longlong)]

    class Item(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar_p), ("value", Value)]

    pdh, query, counter = ctypes.windll.pdh, ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return None
    try:
        # The English name works on every display language.
        if pdh.PdhAddEnglishCounterW(query, _COUNTER, None, ctypes.byref(counter)) or pdh.PdhCollectQueryData(query):
            return None
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        code = pdh.PdhGetFormattedCounterArrayW(counter, _LARGE, ctypes.byref(size), ctypes.byref(count), None)
        if code & 0xFFFFFFFF != _MORE_DATA:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(counter, _LARGE, ctypes.byref(size), ctypes.byref(count), buffer):
            return None
        items = ctypes.cast(buffer, ctypes.POINTER(Item))
        return sum(items[i].value.value for i in range(count.value) if items[i].value.status in (0, 1)) // 1024**2
    finally:
        pdh.PdhCloseQuery(query)


def measure(gpu_total_mb: int | None, own_mb: int, folder: Path) -> Load:
    """own_mb: what Ollama and this PC's voice use. It does not count as busy."""
    battery = psutil.sensors_battery()
    used = gpu_used_mb() if gpu_total_mb else None
    return Load(
        gpu_total_mb=gpu_total_mb,
        gpu_other_mb=None if used is None else max(0, used - own_mb),
        cpu_percent=psutil.cpu_percent(interval=0.3), ram_free_mb=psutil.virtual_memory().available // 1024**2,
        disk_free_gb=round(shutil.disk_usage(folder if folder.exists() else folder.anchor).free / 1024**3, 1),
        on_battery=None if battery is None else not battery.power_plugged)


def within(hours: str | None, now: datetime) -> bool:
    """hours: "22-7" means from 22:00 until 07:00."""
    if not hours:
        return True
    start, end = (int(h) for h in hours.split("-"))
    return start <= now.hour < end if start < end else now.hour >= start or now.hour < end


def waiting(load: Load | None, settings, model_mb: int | None, now: datetime | None = None) -> str | None:
    """Why no new task should start, or None. Work that is already running always finishes."""
    if not within(settings.hours, now or datetime.now()):
        return f"outside its hours ({settings.hours})"
    if load is None:
        return None
    if settings.pause_on_battery and load.on_battery:
        return "running on battery"
    if settings.yield_gpu and model_mb and load.gpu_total_mb and load.gpu_other_mb is not None:
        # A model that never fits is the owner's choice, not a sign of being busy.
        if model_mb < load.gpu_total_mb and load.gpu_total_mb - load.gpu_other_mb < model_mb:
            return "graphics memory is in use by other programs"
    return None
