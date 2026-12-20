"""On-disk run directories: safe paths, atomic writes and SHA-256.

Layout: <root>/<YYYY-MM-DD>/<topic_slug>_<run_id>/<role>/[_t-<task>/][_k-<kind>/]<filename>
"""

import hashlib
import json
import os
import re
import tempfile
from collections.abc import AsyncIterable
from datetime import datetime, timezone
from pathlib import Path

from .names import FILENAME_PATTERN, KIND_PATTERN, ROLE_PATTERN, is_reserved_name

DEFAULT_RUNS_ROOT = Path(__file__).resolve().parent.parent / "runs"
MAX_ARTIFACT_BYTES = 10 * 1024 * 1024
_SLUG_LENGTH = 40  # Keeps full paths under the Windows 260-character limit.


class UnsafePath(ValueError):
    """A name or path that could escape or corrupt the runs root (HTTP 422)."""


class TooLarge(ValueError):
    """An upload over the size limit (HTTP 413)."""


def check_names(role: str, filename: str, kind: str = "output") -> None:
    for label, value, pattern in (("role", role, ROLE_PATTERN),
                                  ("filename", filename, FILENAME_PATTERN),
                                  ("kind", kind, KIND_PATTERN)):
        # A trailing dot is silently dropped by Windows, aliasing another file.
        if not re.fullmatch(pattern, value) or value.endswith(".") or is_reserved_name(value):
            raise UnsafePath(f"unsafe {label}")


def artifact_path(run_dir: str, role: str, task_id: str | None, kind: str,
                  filename: str) -> str:
    """Give each (task, kind) its own folder so equal filenames cannot overwrite.

    The '_' prefix cannot start a filename, so a folder never clashes with a file.
    """
    parts = [run_dir, role]
    if task_id:
        parts.append(f"_t-{task_id[:12]}")
    if kind != "output":
        parts.append(f"_k-{kind}")
    return "/".join([*parts, filename])


def clean_content_type(value: str | None) -> str:
    """Stored as metadata only. Parameters are dropped and junk is not kept."""
    media = (value or "").split(";")[0].strip().lower()
    token = r"[a-z0-9][a-z0-9.+_-]{0,60}"
    # curl --data-binary claims to be a form unless told otherwise.
    if media == "application/x-www-form-urlencoded" or not re.fullmatch(f"{token}/{token}", media):
        return "application/octet-stream"
    return media


def resolve_inside(root: Path, relative: str) -> Path:
    """Join and resolve (following links), refusing anything outside the root."""
    base = Path(root).resolve()
    path = (base / relative).resolve()
    if path == base or not path.is_relative_to(base):
        raise UnsafePath("path escapes the runs root")
    return path


def run_relative_path(topic: str, run_id: str, created_at: float) -> tuple[str, str]:
    """Return (slug, relative directory). The date is UTC."""
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower())[:_SLUG_LENGTH].strip("-") or "run"
    day = datetime.fromtimestamp(created_at, timezone.utc).date().isoformat()
    return slug, f"{day}/{slug}_{run_id}"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_atomic(path: Path, data: bytes) -> None:
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def create_run_dir(root: Path, relative: str, run: dict) -> None:
    directory = resolve_inside(root, relative)
    directory.mkdir(parents=True, exist_ok=False)
    spec = json.dumps(run["spec"], indent=2)
    status = json.dumps({key: run[key] for key in ("run_id", "stage", "status", "created_at")}, indent=2)
    write_atomic(directory / "spec.json", spec.encode())
    write_atomic(directory / "status.json", status.encode())
    write_atomic(directory / "summary.md", f"# {run['topic']}\n".encode())


async def stage_upload(directory: Path, chunks: AsyncIterable[bytes],
                       limit: int) -> tuple[Path, int, str]:
    """Stream to a temp file beside the target; the caller publishes or deletes it.

    Returns (temp path, size, sha256). Temp names start with '.', which
    FILENAME_PATTERN forbids, so they never collide with an artifact.
    """
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    temp, digest, size = Path(name), hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as handle:
            async for chunk in chunks:
                size += len(chunk)
                if size > limit:
                    raise TooLarge(f"artifact exceeds {limit} bytes")
                digest.update(chunk)
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:  # Includes a client disconnect or task cancellation.
        temp.unlink(missing_ok=True)
        raise
    return temp, size, digest.hexdigest()
