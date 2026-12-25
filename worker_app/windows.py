"""The few Windows features the worker app uses: protected storage, start at sign-in, one copy only."""

import ctypes
import os
import subprocess
import sys
import winreg
from ctypes import wintypes
from pathlib import Path

NAME = "AgentWorker"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = subprocess.CREATE_NO_WINDOW


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _crypt(function, data: bytes) -> bytes:
    source, result = _Blob(len(data), ctypes.create_string_buffer(data, len(data))), _Blob()
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):  # 1: never ask.
        raise OSError("Windows could not protect or open the saved token")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)


def protect(data: bytes) -> bytes:
    """Only this Windows account on this PC can open it again."""
    return _crypt(ctypes.windll.crypt32.CryptProtectData, data)


def unprotect(data: bytes) -> bytes:
    return _crypt(ctypes.windll.crypt32.CryptUnprotectData, data)


def launcher() -> Path | None:
    """Worker.exe, when installed. None when run from the project folder."""
    path = Path(sys.executable).resolve().parents[1] / "Worker.exe"
    return path if path.is_file() else None


def autostart() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
            winreg.QueryValueEx(key, NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, access=winreg.KEY_SET_VALUE) as key:
        if on:
            exe = launcher()
            if exe is None:
                raise ValueError("starting with Windows needs the installed app")
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{exe}" --background')
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass


def only_copy() -> bool:
    """True for the first copy in this Windows session. Held until the process ends."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    only_copy.handle = kernel.CreateMutexW(None, False, f"Local\\{NAME}Host")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def open_window(url: str) -> None:
    """Show a page in its own Edge window, or in the usual browser."""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            edge = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
        except OSError:
            continue
        if Path(edge).is_file():
            subprocess.Popen([edge, f"--app={url}", "--window-size=560,820"])
            return
    os.startfile(url)


# The path to start in arrives in an environment variable, never as part of the script.
_PICK = """
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$top = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false}
$pick = New-Object System.Windows.Forms.FolderBrowserDialog
$pick.Description = 'Choose the folder that holds your repos'
$pick.SelectedPath = $env:AGENT_PICK_START
if ($pick.ShowDialog($top) -eq 'OK') { [Console]::Write($pick.SelectedPath) }
"""


def choose_folder(start: str) -> str:
    """Windows' own folder window. "" if it was closed without a choice."""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    done = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command", _PICK],
                          env={**os.environ, "AGENT_PICK_START": start}, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=600, creationflags=NO_WINDOW)
    if done.returncode:
        raise OSError("Windows could not open its folder window; type the path instead")
    return done.stdout.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
