"""Finding the coordinator on the Tailscale network and asking to join it."""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from coordinator.enroll import hash_token, pairing_code

from .windows import NO_WINDOW

TAILSCALE = Path(r"C:\Program Files\Tailscale\tailscale.exe")
PORT = 8000


def _is_coordinator(url: str) -> bool:
    try:
        reply = httpx.get(url + "/enroll/about", timeout=3, trust_env=False)
        return reply.status_code == 200 and reply.json().get("app") == "agent-coordinator"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def tailscale() -> dict | None:
    """Tailscale's own status, or None if it is not installed or not answering."""
    try:
        done = subprocess.run([str(TAILSCALE), "status", "--json"], capture_output=True, timeout=8,
                              creationflags=NO_WINDOW)
        return json.loads(done.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def find() -> list[dict]:
    """Coordinators among the machines that are online now."""
    status = tailscale() or {}
    machines = [status.get("Self") or {}, *(p for p in (status.get("Peer") or {}).values() if p.get("Online"))]
    targets = [(m.get("HostName") or "?", f"http://{m['TailscaleIPs'][0]}:{PORT}") for m in machines[:100] if m.get("TailscaleIPs")]
    with ThreadPoolExecutor(20) as pool:
        found = list(pool.map(lambda t: _is_coordinator(t[1]), targets))
    return [{"name": name, "url": url} for (name, url), yes in zip(targets, found) if yes]


def ask(store, hardware: dict) -> None:
    """Send the question. The new token stays here; only its SHA-256 goes out."""
    choices = store.choices
    if not _is_coordinator(choices.coordinator_url.rstrip("/")):
        raise ValueError("no coordinator answers at this address (it also needs the current version)")
    token = store.new_token()
    reply = httpx.post(choices.coordinator_url.rstrip("/") + "/enroll", timeout=10, trust_env=False, json={
        "node_id": choices.node_id, "token_hash": hash_token(token), "hardware": hardware})
    if reply.status_code != 201:
        raise ValueError(f"the coordinator said no: {_detail(reply)}")
    store.save(request_id=str(reply.json()["request_id"]), paired=False)


def _detail(reply: httpx.Response) -> str:
    try:
        return str(reply.json()["detail"])[:200]
    except (ValueError, KeyError, TypeError):
        return f"error {reply.status_code}"


def code(store) -> str | None:
    token = store.token()
    return pairing_code(store.choices.request_id, hash_token(token)) if token and store.choices.request_id else None


def check(store) -> str:
    """pending, approved, rejected, expired or unreachable. Remembers an approval."""
    url = f"{store.choices.coordinator_url.rstrip('/')}/enroll/{store.choices.request_id}/status"
    try:
        reply = httpx.get(url, timeout=5, trust_env=False)
        status = "expired" if reply.status_code == 404 else str(reply.json()["status"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return "unreachable"
    if status == "approved":
        store.save(paired=True, request_id="")
    return status
