"""A dashboard with sign-in in front of a recording stand-in coordinator, and a software passkey."""
import hashlib
import json
import struct
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn import base64url_to_bytes
from webauthn.helpers import bytes_to_base64url as b64

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import server  # noqa: E402
import signin  # noqa: E402
from passkeys import Store  # noqa: E402

ORIGIN, ME = "https://cc.tail1234.ts.net", "me@example.com"


class Key:
    """What a phone or Windows Hello does, without the hardware. flags 0x45: present, verified, new key."""

    def __init__(self, rp="cc.tail1234.ts.net", origin=ORIGIN):
        self.private, self.id = ec.generate_private_key(ec.SECP256R1()), b"credential-1"
        self.rp, self.origin, self.count = rp, origin, 0

    def _client(self, kind, options):
        return json.dumps({"type": kind, "challenge": options["challenge"], "origin": self.origin}).encode()

    def _data(self, flags):
        self.count += 1
        return hashlib.sha256(self.rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)

    def create(self, options, flags=0x45):
        point = self.private.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: point.x.to_bytes(32, "big"), -3: point.y.to_bytes(32, "big")})
        data = self._data(flags) + bytes(16) + struct.pack(">H", len(self.id)) + self.id + cose
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})
        return self._wrap(clientDataJSON=self._client("webauthn.create", options), attestationObject=attestation)

    def get(self, options, flags=0x05):
        client, data = self._client("webauthn.get", options), self._data(flags)
        signature = self.private.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return self._wrap(clientDataJSON=client, authenticatorData=data, signature=signature)

    def _wrap(self, **response):
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key",
                "response": {k: b64(v) for k, v in response.items()}, "clientExtensionResults": {}}


class Browser:
    """One browser on one device. user=None: a request that did not come through Tailscale."""

    def __init__(self, base, user=ME, origin=ORIGIN):
        self.base, self.user, self.origin, self.cookie = base, user, origin, None

    def call(self, method, path, body=None, headers=()):
        sent = {"Content-Type": "application/json"}
        if self.user:
            sent["Tailscale-User-Login"] = self.user
        if self.origin and method != "GET":
            sent["Origin"] = self.origin
        if self.cookie:
            sent["Cookie"] = self.cookie
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=sent | dict(headers))
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                code, raw, got = reply.status, reply.read(), reply.headers
        except urllib.error.HTTPError as error:
            code, raw, got = error.code, error.read(), error.headers
        if got.get("Set-Cookie"):
            self.set_cookie = got["Set-Cookie"]
            self.cookie = self.set_cookie.split(";")[0]
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, raw

    def register(self, key, code=None, **extra):
        status, options = self.call("POST", "/signin/register/options", {"code": code} if code else {})
        if status != 200:
            return status, options
        return self.call("POST", "/signin/register", {"credential": key.create(options, **extra), "label": "PC"})

    def verify(self, key, **extra):
        status, options = self.call("POST", "/signin/verify/options", {})
        if status != 200:
            return status, options
        return self.call("POST", "/signin/verify", {"credential": key.get(options, **extra)})


class Site:
    def __init__(self, tmp_path):
        self.seen = seen = []

        class Upstream(BaseHTTPRequestHandler):
            def _any(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.command, self.path, self.headers.get("Authorization"), body))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_PUT = do_POST = do_PATCH = do_DELETE = _any

            def log_message(self, *args):
                pass

        self.store = Store(tmp_path / "signin.db")
        self.gate = signin.Gate({"origin": ORIGIN, "allowed_users": ["Me@Example.com"]}, self.store)
        upstream = HTTPServer(("127.0.0.1", 0), Upstream)
        config = {"coordinator_url": f"http://127.0.0.1:{upstream.server_port}",
                  "auth_header": "Authorization", "auth_value": "Bearer SECRET-TOKEN"}
        handler = server.build_handler(config, b"<html></html>", server.load_assets(), self.gate)
        handler.log_message = lambda *args: None
        front = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.servers = (upstream, front)
        for s in self.servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{front.server_port}"

    def changes(self):
        return [s[:2] for s in self.seen if s[0] != "GET"]

    def close(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()


__all__ = ["Browser", "Key", "ME", "ORIGIN", "Site", "base64url_to_bytes", "server", "signin"]
