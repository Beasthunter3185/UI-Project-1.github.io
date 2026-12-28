"""Builds dist/Butler.apk, the phone app: python apps/phone/build.py

Needs a JDK (17 or newer) and the internet once, for three packages of Android's own build tools from Google.
With this command you accept their licence: https://developer.android.com/studio/terms

The app is signed with a key that is made on the first build and stays on this computer. Android installs an update only
if it has the same signature, so keep a copy of the key's folder. The app contains no token, address or key.
"""

import argparse
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE, BUILD, DIST, CACHE = ROOT / "apps" / "phone", ROOT / "build" / "phone", ROOT / "dist", ROOT / "build" / "cache"
WINDOWS = os.name == "nt"
KEYS = Path(os.environ["LOCALAPPDATA"] if WINDOWS else Path.home() / ".local/share") / "CommandCenterPhoneKey"
VERSION, CODE = "1.0", 1
OLDEST, TARGET = 29, 35  # Android 10; Android 15.
SOURCE = "https://dl.google.com/android/repository/"
PLATFORM = ("platform-36_r02.zip", "37607369a28c5b640b3a7998868d45898ebcb777565a0e85f9acf36f29631d2e")
TOOLS = {"win32": ("build-tools_r36_windows.zip", "aa1095cb14d83e483818a748a2c06faaeb8e601561b06a356a119a1b2ca280d3"),
         "linux": ("build-tools_r36_linux.zip", "5d9ac77fb6ff43d9da518a337b4fcf8f9097113df531d99ccefe80ef7ce8250b")}


def tool(name: str) -> str:
    found = shutil.which(name)
    java = shutil.which("java")
    if not found and java:  # Oracle's installer puts java and javac on the path, but not keytool.
        told = subprocess.run([java, "-XshowSettings:properties", "-version"], capture_output=True, text=True, errors="replace").stderr
        home = next((line.split("=", 1)[1].strip() for line in told.splitlines() if line.strip().startswith("java.home =")), "")
        found = shutil.which(name, path=str(Path(home) / "bin")) if home else None
    if not found and os.environ.get("JAVA_HOME"):
        found = shutil.which(name, path=str(Path(os.environ["JAVA_HOME"]) / "bin"))
    return found or sys.exit(f"{name} is missing. Install a JDK, for example: winget install EclipseAdoptium.Temurin.21.JDK")


def run(*command, **more) -> None:
    subprocess.run([str(c) for c in command], check=True, cwd=ROOT, **more)


def package(name: str, sha256: str) -> Path:
    """Downloads and unpacks one package, once. Returns its only folder."""
    file, folder = CACHE / name, CACHE / name.removesuffix(".zip")
    if not file.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        print("Downloading", name)
        urllib.request.urlretrieve(SOURCE + name, file.with_suffix(".part"))
        file.with_suffix(".part").replace(file)
    if hashlib.sha256(file.read_bytes()).hexdigest() != sha256:
        file.unlink()
        sys.exit(f"{name} is not the expected file.")
    if not folder.exists():
        part = folder.with_suffix(".part")
        shutil.rmtree(part, ignore_errors=True)
        with zipfile.ZipFile(file) as archive:
            archive.extractall(part)
            if not WINDOWS:
                for info in archive.infolist():  # zipfile forgets which files are programs.
                    if info.external_attr >> 16 & 0o100:
                        (part / info.filename).chmod(0o755)
        part.rename(folder)
    return next(p for p in folder.iterdir() if p.is_dir())


def signing_key() -> tuple[Path, Path]:
    store, password = KEYS / "phone.p12", KEYS / "password.txt"
    if not store.exists():
        KEYS.mkdir(parents=True, exist_ok=True)
        password.write_text(secrets.token_urlsafe(24), encoding="ascii")
        run(tool("keytool"), "-genkeypair", "-keystore", store, "-storetype", "PKCS12", "-alias", "phone", "-keyalg", "RSA", "-keysize", "3072",
            "-validity", "12000", "-dname", "CN=Command Center", "-storepass:file", password)
        print(f"\nA new signing key is in {KEYS}\nKeep a copy of that folder. Without it you can update the app only by removing it first.\n")
    return store, password


def main() -> None:
    parser = argparse.ArgumentParser(description="Builds dist/Butler.apk")
    parser.add_argument("--install", action="store_true", help="then install it on the phone that is connected by USB (needs adb)")
    wanted = parser.parse_args()
    java, javac = tool("java"), tool("javac")
    platform, tools = package(*PLATFORM), package(*TOOLS[sys.platform])
    exe = ".exe" if WINDOWS else ""
    shutil.rmtree(BUILD, ignore_errors=True)
    for name in ("java", "classes", "dex"):
        (BUILD / name).mkdir(parents=True)
    DIST.mkdir(exist_ok=True)

    run(tools / f"aapt2{exe}", "compile", "--dir", HERE / "res", "-o", BUILD / "res.zip")
    run(tools / f"aapt2{exe}", "link", "-o", BUILD / "raw.apk", "-I", platform / "android.jar", "--manifest", HERE / "AndroidManifest.xml",
        "--java", BUILD / "java", "--min-sdk-version", OLDEST, "--target-sdk-version", TARGET, "--version-code", CODE, "--version-name", VERSION,
        BUILD / "res.zip")
    sources = [*sorted((HERE / "src").rglob("*.java")), *(BUILD / "java").rglob("*.java")]
    run(javac, "-nowarn", "-encoding", "UTF-8", "--release", "17", "-cp", platform / "android.jar", "-d", BUILD / "classes", *sources)
    with zipfile.ZipFile(BUILD / "classes.jar", "w") as jar:
        for file in sorted((BUILD / "classes").rglob("*.class")):
            jar.write(file, file.relative_to(BUILD / "classes").as_posix())
    run(java, "-cp", tools / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", OLDEST, "--lib", platform / "android.jar",
        "--output", BUILD / "dex", BUILD / "classes.jar")
    with zipfile.ZipFile(BUILD / "raw.apk", "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(BUILD / "dex" / "classes.dex", "classes.dex")
    run(tools / f"zipalign{exe}", "-f", "4", BUILD / "raw.apk", BUILD / "aligned.apk")
    store, password = signing_key()
    out = DIST / "Butler.apk"
    signer = ("-jar", tools / "lib" / "apksigner.jar")
    run(java, *signer, "sign", "--v4-signing-enabled", "false", "--ks", store, "--ks-key-alias", "phone", "--ks-pass", f"file:{password}", "--out", out, BUILD / "aligned.apk")
    run(java, *signer, "verify", "--min-sdk-version", OLDEST, out)
    print("Built", out)
    if wanted.install:
        run(shutil.which("adb") or sys.exit("adb is missing: winget install Google.PlatformTools"), "install", "-r", out)


if __name__ == "__main__":
    main()
