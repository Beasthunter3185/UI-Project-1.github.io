"""Sign-in through Tailscale Serve and passkeys for risky changes."""
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from coordinator.config import Settings
from coordinator.main import create_app
from signin_helpers import ME, ORIGIN, Browser, Key, Site, server, signin

RISKY = ("POST", "/api/providers")


@pytest.fixture
def site(tmp_path):
    s = Site(tmp_path)
    yield s
    s.close()


@pytest.fixture
def me(site):
    return Browser(site.base)


@pytest.fixture
def key(site, me):
    """A passkey that exists already; the window it opened is closed again."""
    k = Key()
    assert me.register(k, site.store.new_code())[0] == 200
    assert me.call("POST", "/signin/lock", {})[0] == 200
    return k


@pytest.mark.parametrize("user", [None, "", "someone@else.com", "me@example.com.evil", "me@example.com,x"])
def test_only_listed_accounts_get_anything(site, user):
    stranger = Browser(site.base, user=user)
    for path in ("/", "/core.js", "/signin", "/api/nodes", "/config/poll", "/ollama/tags"):
        status, reply = stranger.call("GET", path)
        assert status == 403 and "SECRET-TOKEN" not in str(reply), path
    assert stranger.call("POST", "/api/runs", {"topic": "x"})[0] == 403 and site.seen == []


def test_signed_in_reading_and_everyday_changes(site, me):
    assert me.call("GET", "/")[0] == 200 and me.call("GET", "/api/nodes")[0] == 200
    assert site.seen[-1][2] == "Bearer SECRET-TOKEN"
    for method, path, body in (("POST", "/api/runs", {"topic": "x"}), ("POST", "/api/nodes/pc-1/compute", {"enabled": False}),
                               ("PATCH", "/api/config", {"role_models": {}}), ("POST", "/api/action-items/a1/resolve", None),
                               ("POST", "/api/schematics", {"title": "t", "repo_id": None, "allow_cloud": False})):
        assert me.call(method, path, body)[0] == 200, path


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/providers", {}), ("PUT", "/providers/p/config", {"api_key": "k"}), ("DELETE", "/providers/p", None),
    ("POST", "/runs/r/loop-schema/approve", {}), ("PATCH", "/nodes/pc/roles", {"roles": []}),
    ("POST", "/repos", {}), ("PATCH", "/repos/r", {}), ("POST", "/publish", {"task_id": "t"}), ("POST", "/tasks", {}),
    ("PATCH", "/config", {"allowed_checks": ["pytest"]}), ("PATCH", "/config", {"role_models": {}, "x": 1}),
    ("POST", "/runs", {"topic": "t", "repo_id": "r"}), ("POST", "/runs", {"topic": "t", "stop_hook_policy": {}}),
    ("POST", "/schematics", {"title": "t", "allow_cloud": True}), ("POST", "/schematics", {"allow_cloud": "true"}),
    ("POST", "/schematics/s/sources", {"allow_cloud": 1}), ("POST", "/something/new", {}),
    ("POST", "/runs?x=1", {"topic": "t"}), ("POST", "/runs/", {"topic": "t"}), ("POST", "//runs", {"topic": "t"}),
    ("POST", "/runs/../providers", {}), ("POST", "/runs/%2e%2e/unblock", {}), ("POST", "/runs", [1])])
def test_risky_changes_need_a_passkey(site, me, key, method, path, body):
    assert me.call(method, "/api" + path, body)[0] == 428, path
    assert site.changes() == []


def test_duplicate_fields_cannot_hide_the_risky_one(site, me):
    status, _ = me.call("POST", "/api/schematics", b'{"allow_cloud": true, "allow_cloud": false}')
    assert status == 200 and site.seen[-1][3] == b'{"allow_cloud": false}'  # Forwarded as it was judged.
    assert me.call("POST", "/api/runs", b"{not json")[0] == 400


def test_a_passkey_opens_five_minutes_for_this_browser_only(site, me, key, monkeypatch):
    assert me.call(*RISKY, {})[0] == 428
    status, state = me.verify(key)
    assert status == 200 and 290 < state["verified_seconds"] <= 300 and state["user"] == ME
    assert me.call(*RISKY, {})[0] == 200
    # Another program on the same PC has the account, but not the session.
    other = Browser(site.base)
    assert other.call("GET", "/signin")[1]["verified_seconds"] == 0 and other.call(*RISKY, {})[0] == 428
    now = time.time()
    monkeypatch.setattr(signin.time, "time", lambda: now + 301)
    assert me.call(*RISKY, {})[0] == 428


@pytest.mark.parametrize("origin", [None, "https://evil.example", "null", ORIGIN + ".evil", "http://cc.tail1234.ts.net"])
def test_other_websites_cannot_change_anything(site, me, key, origin):
    me.verify(key)
    me.origin = origin
    assert me.call("POST", "/api/runs", {"topic": "x"})[0] == 403 and me.call(*RISKY, {})[0] == 403
    assert me.call("POST", "/signin/code", {})[0] == 403 and site.changes() == []


def test_the_first_passkey_needs_a_code_from_the_coordinator(site, me):
    assert me.register(Key())[0] == 403 and me.register(Key(), "AAAAA-AAAAA")[0] == 403
    code = site.store.new_code()
    assert me.register(Key(), code.lower().replace("-", " "))[0] == 200  # As people type it.
    again = Key()
    again.id = b"credential-2"
    assert Browser(site.base).register(again, code)[0] == 403  # Used up.
    assert me.register(again)[0] == 200  # Confirmed session: no code needed.
    assert len(me.call("GET", "/signin")[1]["passkeys"]) == 2


def test_codes_run_out_of_tries_and_time(site, me, monkeypatch):
    code = site.store.new_code()
    for _ in range(5):
        assert me.register(Key(), "WRONG")[0] == 403
    assert me.register(Key(), code)[0] == 403
    code, now = site.store.new_code(), time.time()
    assert code not in str(site.store._run("SELECT * FROM setup_code"))
    monkeypatch.setattr("passkeys.time.time", lambda: now + 601)
    assert me.register(Key(), code)[0] == 403


def test_a_code_for_another_device_needs_the_passkey(site, me, key):
    assert me.call("POST", "/signin/code", {})[0] == 428
    me.verify(key)
    phone, new = Browser(site.base), Key()
    new.id = b"phone"
    assert phone.register(new, me.call("POST", "/signin/code", {})[1]["code"])[0] == 200
    assert phone.call(*RISKY, {})[0] == 200
    # Removing a passkey also closes the windows of the other browsers.
    keys = me.call("GET", "/signin")[1]["passkeys"]
    assert me.call("POST", "/signin/remove", {"credential_id": keys[1]["credential_id"]})[0] == 200
    assert phone.call(*RISKY, {})[0] == 428 and phone.verify(new)[0] == 403


def test_bad_passkey_answers(site, me, key):
    status, options = me.call("POST", "/signin/verify/options", {})
    answer = {"credential": key.get(options)}
    assert me.call("POST", "/signin/verify", answer)[0] == 200
    me.call("POST", "/signin/lock", {})
    assert me.call("POST", "/signin/verify", answer)[0] == 400  # Used challenge.
    me.call("POST", "/signin/verify/options", {})
    assert me.call("POST", "/signin/verify", answer)[0] == 403  # Old answer to a new question.
    assert me.verify(key, flags=0x01)[0] == 403  # Touched, but no fingerprint or PIN.
    for wrong in (Key(rp="evil.example"), Key(origin="https://evil.example"), Key()):
        assert me.verify(wrong)[0] == 403
    key.count = 0  # An older counter: a copy.
    assert me.verify(key)[0] == 403
    for junk in (None, "x", {}, {"id": 5}, {"id": "Y3JlZGVudGlhbC0x"}):
        me.call("POST", "/signin/verify/options", {})
        assert me.call("POST", "/signin/verify", {"credential": junk})[0] == 403
    assert me.call(*RISKY, {})[0] == 428


def test_cookie_and_headers(site, me):
    me.call("GET", "/signin")
    assert me.set_cookie.startswith("__Host-cc=")
    for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
        assert flag in me.set_cookie
    spy = Browser(site.base)
    spy.cookie = "__Host-cc=guessed"
    spy.call("GET", "/signin")
    assert spy.cookie != "__Host-cc=guessed"  # Never adopts a session it did not make.


def test_reset_and_configuration(site, me, key, tmp_path):
    assert site.store.reset() == 1 and me.verify(key)[0] == 409
    good = {"origin": ORIGIN, "allowed_users": [ME], "database": str(tmp_path / "x.db")}
    assert signin.from_config({}, tmp_path) is None
    assert signin.from_config({"signin": good, "listen_host": "127.0.0.1"}, tmp_path).users == {ME}
    for bad in ({"signin": good, "listen_host": "0.0.0.0"}, {"signin": good | {"origin": "http://cc.ts.net"}},
                {"signin": good | {"origin": "cc.ts.net"}}, {"signin": good | {"allowed_users": []}}):
        with pytest.raises(ValueError):
            signin.from_config(bad, tmp_path)


def test_every_dashboard_change_is_known_to_the_gate(tmp_path):
    """The free list names real coordinator routes, so a rename cannot leave a stale hole."""
    paths = create_app(Settings(worker_auth_token="w", dashboard_auth_token="d"), db_path=tmp_path / "s.db",
                       runs_root=tmp_path).openapi()["paths"]
    routes = {(m.upper(), re.sub(r"\{\w+\}", "x", p)) for p, found in paths.items() for m in found}
    for method, pattern in signin._FREE:
        assert any(m == method and pattern.fullmatch(p) for m, p in routes), pattern.pattern
    free = {(m, p) for m, p in routes if m != "GET" and not signin.needs_passkey(m, p, {} if p != "/config" else {"role_models": {}})}
    assert ("POST", "/publish") not in free and ("POST", "/runs/x/loop-schema/approve") not in free
    assert not any("/tasks" in p or "/repos" in p or "publisher" in p for _, p in free)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_helpers_under_node():
    script = """
const S = require(process.argv[1]), assert = require("assert");
assert(S.toText(S.toBytes("-_8AAQ").buffer) === "-_8AAQ");
const o = S.forBrowser({ challenge: "AAEC", user: { id: "AAEC", name: "n" }, excludeCredentials: [{ id: "AAEC", type: "public-key" }] });
assert(o.challenge[2] === 2 && o.user.id[1] === 1 && o.excludeCredentials[0].id.length === 3);
assert(S.reason({ name: "NotAllowedError", message: "" }).startsWith("Not confirmed"));
assert(S.deviceName("Mozilla (iPhone; CPU)") === "iPhone" && S.deviceName("Windows NT 10.0") === "Windows PC");
"""
    asset = Path(server.__file__).with_name("signin.js")
    done = subprocess.run(["node", "-e", script, str(asset)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_unknown_pages_and_odd_bodies_are_answered_and_open_nothing(site, me, key):
    assert me.call("POST", "/signin/open-everything", {})[0] == 404
    assert me.call("POST", "/signin/verify/options", [1])[0] == 422
    assert me.call(*RISKY, {})[0] == 428


def test_a_passkey_and_a_code_count_only_for_whom_and_what_they_are(site, me, key):
    """Two people on one dashboard: neither can use or remove the other's passkey. A wrong code spends nothing."""
    store, mine = site.store, site.store.of_user(ME)[0]["credential_id"]
    store.add("theirs", "other@example.com", "Phone", b"k", 0)
    assert store.find(mine, ME) and store.find("theirs", "other@example.com")
    assert store.find("theirs", ME) is None and store.find(mine, "other@example.com") is None and store.find("unknown", ME) is None
    assert not store.remove("theirs", ME) and len(store.of_user("other@example.com")) == 1
    code = store.new_code()
    assert not store.spend_code("WRONG-CODE1") and store.spend_code(code) and not store.spend_code(code)


def test_a_copy_of_a_passkey_is_noticed_after_the_real_one_was_used(site, me, key):
    for _ in range(3):
        assert me.verify(key)[0] == 200
    key.count -= 2  # The copy stayed behind while the real one went on counting.
    assert me.verify(key)[0] == 403
