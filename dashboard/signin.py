"""Sign-in for the dashboard when it runs behind Tailscale Serve (docs/sign-in.md).

Two locks. Tailscale says which account a request comes from, in a header that Serve sets itself
and strips from what visitors send. That only identifies the device, so anything that matters also
needs a passkey in this browser session: another program on the same PC has the account, but not
the session and not the fingerprint.
"""

import json
import re
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

import ceremony
from passkeys import Store

VERIFIED_SECONDS, SESSION_SECONDS, MAX_SESSIONS = 300, 86400, 500
COOKIE = "__Host-cc"  # The prefix makes browsers insist on Secure, Path=/ and no Domain.
_ID = r"[A-Za-z0-9][A-Za-z0-9._-]*"
# Changes that need no passkey. Everything else does, so a new route is protected until it is
# listed here. Matched against the whole raw path: no query string, no percent signs.
_FREE = [(m, re.compile(p.replace("ID", _ID))) for m, p in (
    ("POST", "/runs"), ("POST", "/runs/(remove|restore)"), ("POST", "/runs/ID/unblock"),
    ("POST", "/runs/ID/loop-schema/reject"), ("POST", "/nodes/ID/(compute|overnight)"),
    ("POST", "/action-items/ID/resolve"), ("POST", "/notifications/(read-all|ID/read)"),
    ("POST", "/enroll/ID/reject"), ("POST", "/providers/ID/test"), ("POST", "/publish/check"), ("POST", "/publish/clear"), ("POST", "/publish/jobs/ID/cancel"), ("PATCH", "/config"),
    ("POST", "/schematics"), ("POST", "/schematics/ID/(messages|generate|freeze|reopen|archive|restore|copy|hand-off)"),
    ("PUT", "/schematics/ID/draft"), ("PATCH", "/schematics/ID"), ("POST", "/schematics/ID/sources"),
    ("PATCH", "/schematics/ID/sources/ID"), ("POST", "/schematics/ID/sources/ID/listing"),
    # Only words: what the assistant proposes is started through the normal routes, with their own rules.
    ("POST", "/assistant/chats"), ("POST", "/assistant/chats/ID/messages"), ("POST", "/assistant/chats/ID/cards/ID/pressed"),
    # Allowing is a permission and Keep changes a folder. Saying no, stopping and throwing away are always free.
    ("POST", "/assistant/chats/ID/stop"), ("POST", "/assistant/permits/ID"), ("POST", "/assistant/workspaces/ID/drop"),
    # Lets this browser hear answers it may already read. Talking never presses a card.
    ("POST", "/voice/ticket"))]


class Refused(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def needs_passkey(method: str, path: str, body) -> bool:
    if not any(m == method and p.fullmatch(path) for m, p in _FREE):
        return True
    if path.startswith("/assistant/permits/"):
        return body != {"answer": "no"}
    if not isinstance(body, dict):
        return body is not None
    if path == "/config":  # Model order and list lengths; the allowed checks are a permission.
        return not body or not set(body) <= {"role_models", "take_turns", "display"}
    if path == "/runs":  # A run on a repo executes model-written code.
        return body.get("repo_id") is not None or body.get("stop_hook_policy") is not None
    # Lets cloud models read a private repo's plan.
    return body.get("allow_cloud", False) is not False


class Session:
    def __init__(self, user: str):
        self.user, self.created, self.verified_until = user, time.time(), 0.0
        self.challenge = None  # (purpose, bytes, expires_at, setup code)

    @property
    def verified(self) -> bool:
        return time.time() < self.verified_until


class Gate:
    def __init__(self, settings: dict, store: Store):
        self.origin = str(settings.get("origin") or "").rstrip("/")
        parts = urlsplit(self.origin)
        if not (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "localhost")) \
                or parts.path or not parts.hostname:
            raise ValueError("signin.origin must be the dashboard's https://... address")
        self.rp_id = parts.hostname
        self.users = {str(u).strip().lower() for u in settings.get("allowed_users") or []} - {""}
        if not self.users:
            raise ValueError("signin.allowed_users must name at least one account")
        self.store, self._sessions, self._lock = store, {}, threading.Lock()

    def user(self, headers) -> str:
        found = headers.get_all("Tailscale-User-Login") or []
        if len(found) != 1 or not found[0].strip():
            raise Refused(403, "No Tailscale account came with this request. Open the dashboard's https "
                               "address on a device that is signed in to Tailscale as you.")
        user = found[0].strip().lower()
        if user not in self.users:
            raise Refused(403, "This Tailscale account may not use the dashboard.")
        return user

    def session(self, headers, user: str) -> tuple[Session, str | None]:
        """The browser's session, or a new one with the cookie to set."""
        try:
            morsel = SimpleCookie(headers.get("Cookie") or "").get(COOKIE)
        except CookieError:
            morsel = None
        with self._lock:
            old = time.time() - SESSION_SECONDS
            self._sessions = {k: s for k, s in self._sessions.items() if s.created > old}
            found = self._sessions.get(morsel.value) if morsel else None
            if found and found.user == user:
                return found, None
            while len(self._sessions) >= MAX_SESSIONS:
                self._sessions.pop(next(iter(self._sessions)))
            key = secrets.token_urlsafe(32)
            self._sessions[key] = fresh = Session(user)
        return fresh, f"{COOKIE}={key}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}"

    def same_page(self, headers) -> None:
        """Another website open in the same browser must not be able to change anything."""
        if headers.get("Origin") != self.origin:
            raise Refused(403, "Changes are accepted only from the dashboard's own page.")

    def check_change(self, method: str, path: str, headers, raw: bytes | None) -> bytes | None:
        """Allow a change, and return the body to pass on: re-written, so what was judged here is
        exactly what the coordinator reads."""
        session, _ = self.session(headers, self.user(headers))
        self.same_page(headers)
        body = _parse(raw)
        if needs_passkey(method, path, body) and not session.verified:
            raise Refused(428, "Confirm this with your passkey.")
        return None if body is None else json.dumps(body).encode()

    def handle(self, method: str, path: str, headers, raw: bytes | None) -> tuple[dict, str | None]:
        """The /signin pages. Returns (reply, cookie to set)."""
        user = self.user(headers)
        session, cookie = self.session(headers, user)
        if (method, path) == ("GET", "/signin"):
            return self._state(session), cookie
        self.same_page(headers)
        body = _parse(raw) or {}
        if not isinstance(body, dict):
            raise Refused(422, "unexpected request")
        action = {("POST", "/signin/register/options"): self._register_options,
                  ("POST", "/signin/register"): self._register,
                  ("POST", "/signin/verify/options"): self._verify_options,
                  ("POST", "/signin/verify"): self._verify,
                  ("POST", "/signin/code"): self._code,
                  ("POST", "/signin/remove"): self._remove,
                  ("POST", "/signin/lock"): self._lock_now}.get((method, path))
        if action is None:
            raise Refused(404, "not found")
        return action(session, body), cookie

    def _state(self, session: Session) -> dict:
        keys = [{k: p[k] for k in ("credential_id", "label", "created_at", "last_used_at")}
                for p in self.store.of_user(session.user)]
        return {"mode": "signin", "user": session.user, "passkeys": keys,
                "verified_seconds": max(0, round(session.verified_until - time.time()))}

    def _need(self, session: Session) -> None:
        if not session.verified:
            raise Refused(428, "Confirm this with your passkey.")

    def _ask(self, session: Session, purpose: str, code: str | None = None) -> bytes:
        value = secrets.token_bytes(32)
        session.challenge = (purpose, value, time.time() + 120, code)
        return value

    def _answer(self, session: Session, purpose: str) -> tuple[bytes, str | None]:
        """The open challenge, usable once."""
        with self._lock:
            held, session.challenge = session.challenge, None
        if held is None or held[0] != purpose or time.time() > held[2]:
            raise Refused(400, "That took too long. Please try again.")
        return held[1], held[3]

    def _register_options(self, session: Session, body: dict) -> dict:
        code = str(body.get("code") or "")
        if not session.verified and not (code and self.store.code_ok(code)):
            raise Refused(403, "The setup code is wrong, used or older than 10 minutes.")
        challenge = self._ask(session, "register", None if session.verified else code)
        return ceremony.register_options(self.rp_id, session.user, challenge, self.store.of_user(session.user))

    def _register(self, session: Session, body: dict) -> dict:
        challenge, code = self._answer(session, "register")
        made = _checked(ceremony.registered, body.get("credential"), challenge, self.rp_id, self.origin)
        if code is not None and not self.store.spend_code(code):
            raise Refused(403, "The setup code was used in the meantime.")
        label = "".join(c for c in str(body.get("label") or "") if c.isprintable())[:40] or "Passkey"
        self.store.add(made["id"], session.user, label, made["public_key"], made["sign_count"])
        session.verified_until = time.time() + VERIFIED_SECONDS
        return self._state(session)

    def _verify_options(self, session: Session, _body: dict) -> dict:
        keys = self.store.of_user(session.user)
        if not keys:
            raise Refused(409, "No passkey is set up yet. Do that under Settings, Sign-in and passkeys.")
        return ceremony.verify_options(self.rp_id, self._ask(session, "verify"), keys)

    def _verify(self, session: Session, body: dict) -> dict:
        challenge, _ = self._answer(session, "verify")
        credential = body.get("credential")
        known = self.store.find(str((credential or {}).get("id")), session.user) if isinstance(credential, dict) else None
        if known is None:
            raise Refused(403, "This passkey is not known here.")
        count = _checked(ceremony.verified, credential, challenge, self.rp_id, self.origin, known)
        self.store.used(known["credential_id"], count)
        session.verified_until = time.time() + VERIFIED_SECONDS
        return self._state(session)

    def _code(self, session: Session, _body: dict) -> dict:
        self._need(session)
        return {"code": self.store.new_code()}

    def _remove(self, session: Session, body: dict) -> dict:
        self._need(session)
        if not self.store.remove(str(body.get("credential_id")), session.user):
            raise Refused(404, "This passkey is not known here.")
        for other in list(self._sessions.values()):  # It may have opened one of these.
            if other is not session and other.user == session.user:
                other.verified_until = 0.0
        return self._state(session)

    def _lock_now(self, session: Session, _body: dict) -> dict:
        session.verified_until = 0.0
        return self._state(session)


def _checked(check, *args):
    try:
        return check(*args)
    except Exception as exc:  # The library's reasons are for developers, and any failure means no.
        raise Refused(403, "The passkey was not accepted.") from exc


def _parse(raw: bytes | None):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise Refused(400, "The request is not valid JSON.") from exc


def from_config(config: dict, base: Path) -> Gate | None:
    """None: no sign-in configured, so the dashboard works as a local page on this PC."""
    settings = config.get("signin")
    if not settings:
        return None
    if config.get("listen_host", "127.0.0.1") != "127.0.0.1":
        # Reached directly, anyone could send the account header themselves.
        raise ValueError("with sign-in on, listen_host must be 127.0.0.1")
    return Gate(settings, Store(Path(settings.get("database") or base / "state" / "signin.db")))
