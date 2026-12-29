"""Builds dist/CommandCenterSetup.exe: python apps/worker/build.py

Needs Windows, Inno Setup 6 and the internet once. The setup contains Python, the worker, its
packages and the three small apps. It contains no token, key or address.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE, BUILD, DIST = ROOT / "apps" / "worker", ROOT / "build" / "worker", ROOT / "dist"
PYTHON = "3.14.6"
# Taken from python.org on 2026-12-22; the programs inside carry the Python Software Foundation's signature.
PYTHON_SHA256 = "df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PLACES = [Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe",
          Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Inno Setup 6/ISCC.exe"]


def run(*command) -> None:
    subprocess.run([str(c) for c in command], check=True, cwd=ROOT)


def runtime() -> None:
    name = f"python-{PYTHON}-embed-amd64.zip"
    file = ROOT / "build" / "cache" / name
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(f"https://www.python.org/ftp/python/{PYTHON}/{name}", file)
    if hashlib.sha256(file.read_bytes()).hexdigest() != PYTHON_SHA256:
        file.unlink()
        sys.exit("The Python download is not the expected file.")
    zipfile.ZipFile(file).extractall(BUILD / "runtime")
    short = "python" + "".join(PYTHON.split(".")[:2])
    # With this file, Python looks nowhere else: no user packages, no environment variables.
    (BUILD / "runtime" / f"{short}._pth").write_text(
        f"{short}.zip\n.\n..\\app\n..\\packages\n..\\packages\\win32\n..\\packages\\win32\\lib\n")


def packages() -> None:
    version = ".".join(PYTHON.split(".")[:2])
    run(sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-compile",
        "--target", BUILD / "packages", "--only-binary=:all:", "--python-version", version,
        "--platform", "win_amd64", "-r", HERE / "requirements.txt")


def check_packages() -> None:
    """The setup's own Python loads what the tools need. mcp uses pywin32, whose files lie apart."""
    run(BUILD / "runtime" / "python.exe", "-c",
        "import pydantic, httpx, cryptography, httpx2, websockets.asyncio.client\n"
        "from mcp import Client\nfrom mcp.client.stdio import stdio_client\n"
        "from mcp.client.streamable_http import streamable_http_client\n"
        # mcp only sets these to None if they do not load. It imports pywintypes first, which finds
        # the DLL that win32api needs; importing win32api first always fails in this folder layout.
        "import pywintypes, win32api, win32con, win32job")


def app() -> None:
    """Only files that git tracks, so nothing private from this folder can slip in."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "coordinator",
                             "worker_node", "worker_app", "publisher", "voice_lab"], cwd=ROOT, capture_output=True, check=True).stdout
    for name in filter(None, listed.decode().split("\0")):
        if Path(name).suffix in (".py", ".html", ".css", ".js", ".sql", ".sh"):
            target = BUILD / "app" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
    # Compiled here, because the installed folder is read-only for the worker.
    run(BUILD / "runtime" / "python.exe", "-m", "compileall", "-q", BUILD / "app", BUILD / "packages")


def main() -> None:
    compiler = next((p for p in PLACES if p.is_file()), None)
    if compiler is None:
        sys.exit("Inno Setup 6 is missing: winget install --id JRSoftware.InnoSetup -e")
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    DIST.mkdir(exist_ok=True)
    runtime()
    packages()
    check_packages()
    app()
    for name, source in (("Worker", HERE), ("Publisher", ROOT / "apps" / "publisher")):
        run(CSC, "/nologo", "/target:winexe", "/optimize+", "/warnaserror+", f"/out:{BUILD / name}.exe",
            f"/win32icon:{HERE / 'app.ico'}", "/r:System.dll", "/r:System.Drawing.dll", "/r:System.Security.dll",
            "/r:System.Windows.Forms.dll", *sorted(source.glob("*.cs")))
    run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ROOT / "apps/dashboard/build.ps1")
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("worker_app", ROOT / "worker_app" / "__init__.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    run(compiler, "/Q", f"/DVersion={module.VERSION}", HERE / "setup.iss")
    print("Built", DIST / "CommandCenterSetup.exe")


if __name__ == "__main__":
    main()
