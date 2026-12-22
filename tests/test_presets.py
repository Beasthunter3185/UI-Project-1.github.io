"""Dashboard preset autofill and the live-catalog audit script."""
import importlib.util
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import httpx
import pytest

from coordinator.providers import DEFAULT_URLS

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
PROVIDERS = (ROOT / "dashboard" / "providers.js").read_text(encoding="utf-8")
EVERYTHING = HTML + "".join(p.read_text(encoding="utf-8") for p in (ROOT / "dashboard").glob("*.js"))
RETIRED = ("gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-2.5-flash", "gemma2-9b-it")

spec = importlib.util.spec_from_file_location("check", ROOT / "scripts" / "check_provider_catalogs.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_presets_have_default_urls_and_no_retired_ids():
    block = re.search(r"const PRESETS = \{(.*?)\n\};", PROVIDERS, re.S).group(1)
    for kind, url in DEFAULT_URLS.items():
        assert f'url: "{url}"' in block, kind  # Mirrors the coordinator's defaults.
    assert 'openai_compat: {' in block
    for old in RETIRED:  # Nowhere in the dashboard, not only in the presets.
        assert not re.search(rf'(?<![\w.-]){re.escape(old)}(?![\w.-])', EVERYTHING), old
    assert 'placeholder="base_url' in HTML and 'id="provUrl"' in HTML
    assert 'id="provUrl" style' not in HTML and "hidden" not in re.search(r'<input id="provUrl"[^>]*>', HTML).group(0)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_apply_preset_fills_the_visible_url_input():
    presets = re.search(r"const PRESETS = \{.*?\n\};", PROVIDERS, re.S).group(0)
    funcs = "".join(re.search(rf"function {n}\(\) \{{.*?\n\}}\n", PROVIDERS, re.S).group(0)
                    for n in ("applyPreset", "onKindChange"))
    script = f"""
    const el = {{}};
    const $ = (id) => el[id] || (el[id] = {{ value: "" }});
    {presets}
    const showFreeToggle = () => {{}};
    const knownUrls = () => Object.values(PRESETS).map((x) => x.url).filter(Boolean);
    {funcs}
    const out = {{}};
    for (const name of Object.keys(PRESETS)) {{
      $("provPreset").value = name; applyPreset();
      out[name] = [$("provUrl").value, $("provModel").value, $("provKind").value, $("provFree").checked];
    }}
    $("provUrl").value = "https://mine.example/v1"; $("provKind").value = "groq"; onKindChange();
    out.custom = $("provUrl").value;       // A typed host survives a kind change.
    $("provUrl").value = ""; $("provKind").value = "groq"; onKindChange();
    out.filled = $("provUrl").value;
    console.log(JSON.stringify(out));
    """
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True,
                                    check=True).stdout)
    for kind, url in DEFAULT_URLS.items():
        assert got[kind][0] == url and got[kind][2] == kind
    assert got["gemini"][1] == "" and got["openai_compat"][0] == ""
    assert got["openrouter"][1] == "openrouter/free" and got["openrouter"][3] is True
    assert got["custom"] == "https://mine.example/v1"
    assert got["filled"] == DEFAULT_URLS["groq"]


def fake(models):
    def handler(request):
        key = "x-goog-api-key" in request.headers
        if key:
            return httpx.Response(200, json={"models": [
                {"name": f"models/{m}", "supportedGenerationMethods": ["generateContent"]}
                for m in models["gemini"]]})
        host = request.url.host
        kind = "groq" if "groq" in host else "openrouter"
        return httpx.Response(200, json={"data": [{"id": m} for m in models[kind]]})
    return httpx.MockTransport(handler)


def run(argv, models, env, capsys):
    lines = []
    code = check.main(argv, env=env, transport=fake(models), out=lines.append)
    return code, "\n".join(lines)


ENV = {"GEMINI_API_KEY": "AIzaSECRETSECRETSECRET1", "GROQ_API_KEY": "gsk_SECRETSECRETSECRET",
       "OPENROUTER_API_KEY": "sk-or-SECRETSECRET1234"}


def test_audit_all_present_exits_zero_and_never_prints_keys(capsys):
    models = {"gemini": ["gemini-x"], "groq": ["llama-3.1-8b-instant"],
              "openrouter": ["openrouter/free"]}
    code, text = run(["--model", "gemini=gemini-x"], models, ENV, capsys)
    assert code == 0 and "present  gemini  gemini-x" in text
    assert "MISSING" not in text and not any(v in text for v in ENV.values())


def test_audit_missing_default_exits_nonzero(capsys):
    models = {"gemini": ["gemini-x"], "groq": ["other"], "openrouter": []}
    code, text = run(["--model", "gemini=gemini-gone"], models, ENV, capsys)
    assert code == 1
    assert "MISSING  gemini  gemini-gone" in text and "MISSING  groq  llama-3.1-8b-instant" in text


def test_audit_skips_providers_without_keys_and_reads_only_enabled_rows(tmp_path, capsys):
    db = tmp_path / "s.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE providers (label, kind, default_model, enabled)")
        conn.executemany("INSERT INTO providers VALUES (?,?,?,?)", [
            ("Live", "groq", "g-live", 1), ("disabled-row", "groq", "g-disabled", 0)])
    models = {"groq": ["g-live", "llama-3.1-8b-instant"]}
    code, text = run(["--db", str(db)], models, {"GROQ_API_KEY": "gsk_SECRETSECRETSECRET"}, capsys)
    assert code == 0 and "SKIP  openrouter" in text and "g-live" in text
    assert "g-disabled" not in text


def test_audit_unreadable_catalog_exits_two(capsys):
    lines = []
    bad = httpx.MockTransport(lambda r: httpx.Response(401, text="bad key AIzaSECRET"))
    code = check.main([], env={"GROQ_API_KEY": "gsk_SECRETSECRETSECRET"}, transport=bad,
                      out=lines.append)
    assert code == 2 and "HTTP 401" in "\n".join(lines) and "AIzaSECRET" not in "\n".join(lines)
