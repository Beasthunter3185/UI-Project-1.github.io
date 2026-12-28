"""The pure parts of the permission window (dashboard/permits.js)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
SCRIPT = Path(__file__).resolve().parents[1] / "dashboard" / "permits.js"


def run_node(expression, value):
    code = f"const m = require({json.dumps(str(SCRIPT))}), input = {json.dumps(value)}; console.log(JSON.stringify({expression}))"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout)


def test_a_diff_is_shown_without_gits_own_lines():
    diff = "diff --git a/x y.py b/x y.py\nindex 1..2 100644\n--- a/x y.py\n+++ b/x y.py\n@@ -1 +1 @@\n-old\n+new\n same"
    assert run_node("m.lines(input)", diff) == [
        {"kind": "file", "text": "x y.py"}, {"kind": "place", "text": "@@ -1 +1 @@"}, {"kind": "minus", "text": "-old"},
        {"kind": "plus", "text": "+new"}, {"kind": "", "text": " same"}]


def test_a_check_from_before_the_last_change_says_so():
    space = {"checks": {"pytest": {"status": "passed", "current": False}, "ruff": {"status": "failed", "current": True}}}
    assert run_node("m.checks(input)", space) == "pytest passed (before the last change), ruff failed"
    assert run_node("m.checks(input)", {"checks": {}}) == "No check was run on these changes."
