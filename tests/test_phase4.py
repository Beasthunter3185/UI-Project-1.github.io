"""Handoff notes, short rework lists and section notes."""

from coordinator import handoff_notes
from worker_node import notes

import repo_helpers as repos
from conftest import DASH, WORKER
from test_swarm_loop import FakeRunner, enable, work


class Recording(FakeRunner):
    def __init__(self, reply, seen):
        super().__init__(reply)
        self.seen = seen

    async def generate(self, prompt, model, check):
        self.seen.append(prompt)
        return await super().generate(prompt, model, check)


def test_notes_and_problems_are_picked_out():
    answer = "def a():\n    pass\n\n**HANDOFF NOTES:**\na() is in a.py"
    assert handoff_notes.notes_from(answer) == "a() is in a.py"
    assert "def is_x(s):" in handoff_notes.notes_from("def is_x(s):\n    return s")
    assert "[notes cut here]" in handoff_notes.notes_from("HANDOFF NOTES:\n" + "x" * 5000)
    review = "Long talk.\nPROBLEMS:\n1. spaces\n2. capitals\nVERDICT: FAIL"
    assert handoff_notes.problems(review) == "1. spaces\n2. capitals"
    # A heading without a colon, as gemma writes it: the optional ideas above it must not reach the developer.
    heading = "1. Read in chunks, e.g. `file.read(4096)`.\n\n### Problems\n1. `_` counts as a word.\n\nVERDICT: FAIL"
    assert handoff_notes.problems(heading) == "1. `_` counts as a word."
    assert handoff_notes.problems("Problems were found.\nVERDICT: FAIL") == "Problems were found.\nVERDICT: FAIL"
    assert handoff_notes.problems("no list here\nVERDICT: FAIL") == "no list here\nVERDICT: FAIL"


def test_a_later_part_and_a_rework_are_told_what_came_before(client, app, tmp_path):
    enable(client)
    client.patch("/nodes/pc/roles", json={"roles": ["developer", "tester", "contrarian"]}, headers=DASH)
    rid = client.post("/runs", json={"topic": "Palindrome", "auto_fan_out": False,
                                     "preferred_backend": "ollama", "max_retries": 3},
                      headers=DASH).json()["run_id"]
    client.post(f"/runs/{rid}/loop-schema", headers=DASH, json={
        "run_id": rid, "requires_approval": False, "sub_loops": [
            {"sub_loop_id": "core", "goal": "Write is_palindrome", "roles": ["developer", "tester"]},
            {"sub_loop_id": "cli", "goal": "Add a CLI", "depends_on": ["core"],
             "roles": ["developer"]}]}).raise_for_status()
    seen = []
    for reply in ["FIRST ANSWER\nHANDOFF NOTES:\nis_palindrome(s) in core.py",
                  "Talk.\nPROBLEMS:\n1. ignore capitals\nVERDICT: FAIL",
                  "SECOND ANSWER\nHANDOFF NOTES:\nis_palindrome(s), ignores case",
                  "Fine.\nVERDICT: PASS", "cli code"]:
        work(app, tmp_path, runner=Recording(reply, seen))
    first, review, rework, _, cli = seen
    assert handoff_notes.HEADING in first and "PROBLEMS:" in review
    assert "Your previous answer:\nFIRST ANSWER" in rework
    assert "1. ignore capitals" in rework and "Talk." not in rework
    assert "is_palindrome(s), ignores case" in cli and "SECOND ANSWER" not in cli
    stored = client.get(f"/runs/{rid}", headers=DASH).json()["tasks"]
    assert all("Your previous answer" not in t["payload"]["prompt"] for t in stored)


def test_section_notes_list_only_files_that_exist(tmp_path):
    (tmp_path / "a.py").write_text("x", encoding="utf-8")
    notes.write(tmp_path, "core", "Write it", ["a.py", "gone.py"])
    assert notes.listed(notes.read(tmp_path, "core")) == ["a.py"]
    notes.write(tmp_path, "../escape", "no", ["a.py"])
    assert not (tmp_path / "docs" / "escape.md").exists()


def test_a_repo_part_leaves_notes_the_next_part_reads(client, app, tmp_path):
    repo = repos.make_repo(tmp_path / "repos")
    repos.enable(client)
    rid = repos.repo_run(client, repos.register(client), auto_fan_out=False)
    client.post(f"/runs/{rid}/loop-schema", headers=DASH, json={
        "run_id": rid, "requires_approval": False, "sub_loops": [
            {"sub_loop_id": "core", "goal": "Fix adding", "roles": ["developer"]},
            {"sub_loop_id": "docs", "goal": "Describe it", "depends_on": ["core"],
             "roles": ["developer"]}]}).raise_for_status()
    runner = repos.Runner(repos.GOOD, repos.block("about.md", "Adds two numbers.\n"))
    repos.work(app, tmp_path, runner)
    repos.work(app, tmp_path, runner)
    note = repos.sh(repo, "show", f"wip/{rid}/core:docs/agent-notes/core.md")
    assert notes.listed(note) == ["calc.py"] and "Fix adding" in note
    second = runner.prompts[1]
    assert "Notes on the sections you build on:" in second and "return a + b" in second
