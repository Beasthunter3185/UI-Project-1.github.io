"""Rules for names: path components (roles, kinds, filenames) and git metadata."""

import re
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

ROLE_PATTERN = r"^[a-z][a-z0-9_-]{0,31}$"
KIND_PATTERN = r"^[a-z][a-z0-9_-]{0,15}$"
FILENAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
_RESERVED = {"con", "prn", "aux", "nul",
             *(f"{port}{n}" for port in ("com", "lpt") for n in range(10))}


def is_reserved_name(name: str) -> bool:
    """Windows device names stay reserved even with an extension (nul.txt)."""
    return name.split(".")[0].lower() in _RESERVED


def _not_reserved(role: str) -> str:
    if is_reserved_name(role):
        raise ValueError("reserved device name")
    return role


RoleName = Annotated[str, StringConstraints(pattern=ROLE_PATTERN),
                     AfterValidator(_not_reserved)]
Roles = Annotated[list[RoleName], Field(max_length=16)]


# owner/name, https://host/path or git@host:path. No user:password@ in a URL and
# no query string, so a credential cannot ride along into the database.
_REPO = re.compile(
    r"(?:https://[A-Za-z0-9.-]+(?::\d+)?/|git@[A-Za-z0-9.-]+:)?"
    r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)+")
_TOKEN = re.compile(r"gh[pousr]_[A-Za-z0-9]{16}|github_pat_|glpat-")


def _no_token(value: str) -> str:
    if _TOKEN.search(value):
        raise ValueError("looks like an access token; never send credentials")
    return value


def _repo(value: str) -> str:
    if not _REPO.fullmatch(value) or ".." in value:
        raise ValueError("repo must be owner/name, an https URL or git@host:path")
    return _no_token(value)


def _branch(value: str) -> str:
    """A subset of git's ref name rules."""
    parts = value.split("/")
    if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", value) or ".." in value
            or value.endswith(".")
            or any(not p or p.startswith(".") or p.endswith(".lock") for p in parts)):
        raise ValueError("invalid branch name")
    return _no_token(value)


def _relative_file(value: str) -> str:
    """A path inside a repo, with forward slashes: never absolute, never climbing out."""
    parts = value.split("/")
    if ("\\" in value or ":" in value or not value.isprintable()
            or any(p in ("", ".", "..") or p.lower() == ".git" for p in parts)):
        raise ValueError("must be a relative path with forward slashes")
    return value


RelativeFile = Annotated[str, StringConstraints(min_length=1, max_length=200),
                         AfterValidator(_relative_file)]
RepoRef = Annotated[str, StringConstraints(max_length=500), AfterValidator(_repo)]
BranchName = Annotated[str, StringConstraints(max_length=200), AfterValidator(_branch)]
CommitSha = Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{7,64}$")]
