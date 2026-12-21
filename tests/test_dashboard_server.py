"""dashboard/server.py proxies every method the dashboard uses, with the token added."""
import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "dashboard_server", Path(__file__).resolve().parents[1] / "dashboard" / "server.py")
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)


@pytest.fixture
def proxy():
    seen = []

    class Upstream(BaseHTTPRequestHandler):
        def _any(self):
            length = int(self.headers.get("Content-Length", "0"))
            seen.append((self.command, self.path, self.headers.get("Authorization"),
                         self.rfile.read(length)))
            code = 204 if self.command == "DELETE" else 200
            body = b"" if code == 204 else b'{"ok":true}'
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_PUT = do_POST = do_PATCH = do_DELETE = _any

        def log_message(self, *args):
            pass

    upstream = HTTPServer(("127.0.0.1", 0), Upstream)
    config = {"coordinator_url": f"http://127.0.0.1:{upstream.server_port}",
              "auth_header": "Authorization", "auth_value": "Bearer SECRET-TOKEN"}
    front = HTTPServer(("127.0.0.1", 0), server.build_handler(config, b"<html></html>"))
    for s in (upstream, front):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{front.server_port}", seen
    for s in (upstream, front):
        s.shutdown()
        s.server_close()


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read()


def test_delete_and_put_are_proxied_with_the_token(proxy):
    base, seen = proxy
    assert call(base, "DELETE", "/api/providers/p1/credentials?keep_defaults=false")[0] == 204
    assert call(base, "PUT", "/api/providers/p1/config", {"default_model": "m"})[0] == 200
    assert seen[0][:3] == ("DELETE", "/providers/p1/credentials?keep_defaults=false",
                           "Bearer SECRET-TOKEN")
    assert seen[1][0] == "PUT" and json.loads(seen[1][3]) == {"default_model": "m"}


def test_index_is_served_and_other_paths_404(proxy):
    base, _ = proxy
    assert call(base, "GET", "/") == (200, b"<html></html>")
    with pytest.raises(urllib.error.HTTPError) as err:
        call(base, "DELETE", "/providers/p1")
    assert err.value.code == 404


def test_ollama_tags_helper_is_read_only_and_sends_no_token():
    seen = []

    class Ollama(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            body = json.dumps({"models": [{"name": "llama3.1:8b"}, {"name": "hf.co/org/m"},
                                          {"nope": 1}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    upstream = HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    config = {"ollama_url": f"http://127.0.0.1:{upstream.server_port}",
              "auth_header": "Authorization", "auth_value": "Bearer SECRET-TOKEN"}
    front = HTTPServer(("127.0.0.1", 0), server.build_handler(config, b""))
    threading.Thread(target=front.serve_forever, daemon=True).start()
    try:
        _, body = call(f"http://127.0.0.1:{front.server_port}", "GET", "/ollama/tags")
        assert json.loads(body) == {"models": ["llama3.1:8b", "hf.co/org/m"]}
        assert seen == [("/api/tags", None)]
        assert server.ollama_models({}) == []
        assert server.ollama_models({"ollama_url": "file:///etc"}) == []
        assert server.ollama_models({"ollama_url": "http://127.0.0.1:9"}) == []
    finally:
        for s in (upstream, front):
            s.shutdown()
            s.server_close()
