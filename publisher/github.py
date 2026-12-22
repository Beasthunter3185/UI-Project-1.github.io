"""The few GitHub API calls the publisher makes. Replies are never logged or passed on whole."""

import httpx

from .bare import PublishError

API = "https://api.github.com"
_HINTS = {401: "GitHub does not accept the token (wrong or expired)",
          403: "the token may not do this, or GitHub's rate limit is reached",
          404: "GitHub cannot find the repo, or the token has no access to it",
          301: "the repo was renamed or moved; update its address"}


class GitHub:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None):
        # trust_env=False: no proxy or netrc entry may pick up the token.
        self._http = httpx.Client(base_url=API, timeout=20, transport=transport, trust_env=False, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10", "User-Agent": "agent-publisher"})

    def _call(self, method: str, path: str, **extra):
        try:
            reply = self._http.request(method, path, **extra)
            if reply.is_success:
                return reply.json()
            message = str(reply.json().get("message", ""))[:120] if reply.status_code == 422 else ""
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise PublishError(f"GitHub did not answer properly ({type(exc).__name__})") from exc
        hint = _HINTS.get(reply.status_code) or message or "unexpected answer"
        raise PublishError(f"GitHub error {reply.status_code}: {hint}")

    def repo(self, name: str) -> dict:
        found = self._call("GET", f"/repos/{name}")
        return {"private": bool(found.get("private", True)), "archived": bool(found.get("archived"))}

    def draft_pr(self, name: str, branch: str, base: str, title: str, body: str) -> str:
        """The open pull request for this branch, or a new draft one."""
        owner = name.split("/")[0]
        found = self._call("GET", f"/repos/{name}/pulls", params={
            "head": f"{owner}:{branch}", "base": base, "state": "open"})
        if not found:
            found = [self._call("POST", f"/repos/{name}/pulls", json={
                "title": title[:200], "head": branch, "base": base, "body": body, "draft": True})]
        return str(found[0].get("html_url", ""))
