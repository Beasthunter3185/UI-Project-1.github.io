"""The newest commit of a public GitHub branch, from GitHub's public page. No token, ever.

Only the preflight list uses it, and only to say "your PC may be behind". A private repo, a
rate limit or a slow network just gives None. It is cached, so a dashboard that refreshes the
list does not turn into a stream of requests.
"""

import re
import threading
import time
from urllib.parse import quote

import httpx

TTL_SECONDS, FAILED_TTL_SECONDS, TIMEOUT_SECONDS = 60, 30, 5.0
_URL = re.compile(r"https://github\.com/([A-Za-z0-9_][A-Za-z0-9_.-]*)/([A-Za-z0-9_][A-Za-z0-9_.-]*?)(?:\.git)?/?")
_cache: dict[tuple[str, str, str], tuple[float, str | None]] = {}
_lock = threading.Lock()


def owner_and_name(url: str | None) -> tuple[str, str] | None:
    found = _URL.fullmatch(url or "")
    return (found.group(1), found.group(2)) if found else None


def latest(owner: str, name: str, branch: str) -> str | None:
    """The full commit id GitHub shows for the branch, or None if it could not be read."""
    key = (owner.lower(), name.lower(), branch)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    sha = None
    try:
        if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", branch) and ".." not in branch:
            reply = httpx.get(
                f"https://api.github.com/repos/{owner}/{name}/commits/{quote(branch, safe='/')}",
                headers={"Accept": "application/vnd.github.sha", "User-Agent": "agent-command-center"},
                timeout=TIMEOUT_SECONDS, follow_redirects=False)
            text = reply.text.strip()
            if reply.status_code == 200 and re.fullmatch(r"[0-9a-f]{40}", text):
                sha = text
    except httpx.HTTPError:
        pass  # Not logged with detail: the message could carry the address.
    with _lock:
        _cache[key] = (time.time() + (TTL_SECONDS if sha else FAILED_TTL_SECONDS), sha)
    return sha
