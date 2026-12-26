"""Saving code and choosing folders: the pure parts of code-files.js and folders.js, under node."""
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


def node(tmp_path, script, *names):
    path = tmp_path / "t.js"
    path.write_text(script, encoding="utf-8")
    done = subprocess.run(["node", str(path), *(str(DASHBOARD / n) for n in names)], capture_output=True)
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout


def test_files_are_found_in_an_answer(tmp_path):
    node(tmp_path, r"""
const C = require(process.argv[2]), assert = require("assert");
const names = (text, part = "core") => C.parse(text, part).map((f) => [f.path, f.guessed]);
const block = (before, info, body = "x\n") => `${before}\n\`\`\`${info}\n${body}\`\`\`\n`;
for (const line of ["app/main.py", "**app/main.py**", "### `app/main.py`", "File: app/main.py", "1. **app/main.py** (new):", "app\\main.py"]) {
  assert.strictEqual(C.collect([{ part: "core", text: block(line, "python") }]).files[0].path, "app/main.py", line);
}
assert.deepStrictEqual(names(block("text", 'js title="a.js"')), [["a.js", false]]);
assert.deepStrictEqual(names(block("text", "python:b.py")), [["b.py", false]]);
assert.deepStrictEqual(names(block("Intro", "python", "# core/c.py\nx = 1\n")), [["core/c.py", false]]);
// A sentence about a file is not its name, and commands are not files.
assert.deepStrictEqual(names(block("You can use main.py like this:", "python")), [["core.py", true]]);
assert.deepStrictEqual(names(block("Run it with python main.py", "bash")), []);
assert.deepStrictEqual(names(block("a", "python") + block("b", "python")), [["core.py", true], ["core-2.py", true]]);
assert.deepStrictEqual(names(block("a.py", "python") + "HANDOFF NOTES:\n" + block("b.py", "python")), [["a.py", false]]);
assert.deepStrictEqual(names("=== FILE: z.py ===\nq\n=== END FILE ===\n"), [["z.py", false]]);
assert.strictEqual(C.parse(block("a.py", "python", "l1\nl2\n"), "p")[0].text, "l1\nl2\n");
// Nothing may leave the chosen folder or touch its git data.
for (const bad of ["../a.py", "a/../../b.py", "/etc/a.py", "C:\\a.py", "C:a.py", ".git/hooks/a.py", "x/.GIT/a.py", "con.py", "a//b.py", "a /b.py", ""]) assert.strictEqual(C.safePath(bad), null, bad);
const got = C.collect([{ part: "core", text: block("App.py", "python", "old\n") }, { part: "cli", text: block("app.py", "python", "new\n") + block("../x.py", "python") }]);
assert.deepStrictEqual(got.files.map((f) => [f.path, f.text, f.replaces]), [["app.py", "new\n", "core"]]);
assert.deepStrictEqual(got.refused, ["../x.py"]);
""", "code-files.js")


def test_the_zip_opens(tmp_path):
    files = {"a.py": "print('hé')\n", "dir/empty.txt": ""}
    data = node(tmp_path, f"""
const C = require(process.argv[2]);
process.stdout.write(Buffer.concat(C.zip({json.dumps([{"path": p, "text": t} for p, t in files.items()])})));
""", "code-files.js")
    with zipfile.ZipFile(io.BytesIO(data)) as found:
        assert found.testzip() is None
        assert {n: found.read(n).decode() for n in found.namelist()} == files


def test_repo_facts_never_carry_a_token(tmp_path):
    node(tmp_path, r"""
const { gitFacts, shortName } = require(process.argv[2]), assert = require("assert");
const config = (url) => `[core]\n\tbare = false\n[remote "origin"]\n\turl = ${url}\n\tfetch = +refs\n[branch "main"]\n`;
for (const url of ["https://github.com/me/my.app.git", "https://ghp_secret@github.com/me/my.app", "https://me:pw@github.com/me/my.app.git", "git@github.com:me/my.app.git", "ssh://git@github.com/me/my.app.git"]) {
  assert.deepStrictEqual(gitFacts(config(url), null, "ref: refs/heads/dev\n"), { url: "https://github.com/me/my.app", branch: "dev" }, url);
}
assert.strictEqual(gitFacts(config("https://evil.example/github.com/me/x"), null, null).url, "");
assert.deepStrictEqual(gitFacts("[core]", "ref: refs/remotes/origin/trunk\n", "ref: refs/heads/dev"), { url: "", branch: "trunk" });
assert.strictEqual(shortName("My Cool App!"), "my-cool-app");
assert.strictEqual(shortName("a".repeat(39) + " b"), "a".repeat(39));
""", "folders.js")
