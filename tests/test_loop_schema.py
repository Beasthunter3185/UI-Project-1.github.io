"""Payload models and branch helpers (coordinator/loop_schema.py)."""
import pytest
from pydantic import ValidationError

from coordinator.loop_schema import (BranchRuleError, LoopSchema, ProgressReport, ScoperOutput,
                                     SubLoop, Trigger, assert_writable, ckpt_branch,
                                     fallback_branch, is_protected, parse_branch,
                                     quarantine_branch, wip_branch)

RUN = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
SHA = "0123456789abcdef0123456789abcdef01234567"


def report(**extra):
    base = dict(run_id=RUN, sub_loop_id="main", attempt=1, last_completed_stage="RUN",
                verdict="PASS", artifact_refs=["art1"], open_blockers=[], next_action="review",
                branch=wip_branch(RUN, "main"), base_sha=SHA)
    return ProgressReport(**{**base, **extra})


def test_branch_names_round_trip():
    assert wip_branch(RUN, "main") == f"wip/{RUN}/main"
    assert ckpt_branch(RUN, "api-v2", 3) == f"ckpt/{RUN}/api-v2-a3"
    assert quarantine_branch(RUN) == f"quarantine/{RUN}"
    assert parse_branch(wip_branch(RUN, "api-v2")) == {
        "kind": "wip", "run_id": RUN, "sub_loop": "api-v2", "attempt": None, "revision": 1}
    assert parse_branch(ckpt_branch(RUN, "api-a1", 2))["attempt"] == 2  # '-a1' is in the name
    assert parse_branch(ckpt_branch(RUN, "api-a1", 2))["sub_loop"] == "api-a1"
    assert parse_branch(quarantine_branch(RUN))["kind"] == "quarantine"
    for other in ("main", "feature/x", f"wip/{RUN}", f"ckpt/{RUN}/main", "wip//main"):
        assert parse_branch(other) is None


def test_protected_branches_and_fallback_names():
    for name in ("main", "master", "develop", "release/1.0", "hotfix/x"):
        assert is_protected(name)
    assert is_protected("trunk-x", base_branch="trunk-x") and not is_protected("wip/x/y")
    taken = {wip_branch(RUN, "main")}
    assert fallback_branch(wip_branch(RUN, "main"), taken) == f"wip/{RUN}/main-r2"
    taken.add(f"wip/{RUN}/main-r2")
    assert fallback_branch(wip_branch(RUN, "main"), taken) == f"wip/{RUN}/main-r3"
    assert fallback_branch("wip/x/free", set()) == "wip/x/free"
    assert parse_branch(f"wip/{RUN}/main-r3")["revision"] == 3
    assert parse_branch(f"ckpt/{RUN}/main-a2-r2")["revision"] == 2


def test_writable_rules():
    wip, ckpt = wip_branch(RUN, "main"), ckpt_branch(RUN, "main", 1)
    assert assert_writable(wip, existing={wip})["kind"] == "wip"      # wip may be moved
    assert assert_writable(ckpt)["kind"] == "ckpt"                    # first write is fine
    for name, existing in ((ckpt, {ckpt}), (quarantine_branch(RUN), {quarantine_branch(RUN)}),
                           ("main", set()), ("feature/x", set()), ("dev", set())):
        with pytest.raises(BranchRuleError):
            assert_writable(name, base_branch="dev", existing=existing)
    with pytest.raises(BranchRuleError):
        assert_writable(wip_branch(RUN, "main"), base_branch=wip_branch(RUN, "main"))


def test_progress_report_fields_and_branch_matching():
    ok = report()
    assert ok.last_completed_stage == "RUN" and ok.base_sha == SHA
    assert report(last_completed_stage=None, verdict=None).verdict is None
    report(branch=ckpt_branch(RUN, "main", 1))
    report(branch=quarantine_branch(RUN), sub_loop_id="other")
    bad = (dict(branch="main"), dict(branch=wip_branch("zzzzzzzz9", "main")),
           dict(branch=wip_branch(RUN, "other")), dict(branch=ckpt_branch(RUN, "main", 2)),
           dict(base_sha="xyz"), dict(attempt=-1), dict(verdict="MAYBE"),
           dict(last_completed_stage="DONE"), dict(extra_field=1),
           dict(branch="wip/../etc"), dict(sub_loop_id="Bad Id"))
    for change in bad:
        with pytest.raises(ValidationError):
            report(**change)
    with pytest.raises(ValidationError):
        ProgressReport(run_id=RUN, sub_loop_id="main", attempt=0)  # branch and base_sha needed


def loop(*subs):
    return LoopSchema(run_id=RUN, sub_loops=list(subs))


def test_loop_schema_graph_rules():
    a = SubLoop(sub_loop_id="a", goal="first")
    b = SubLoop(sub_loop_id="b", goal="second", depends_on=["a"])
    assert loop(a, b).requires_approval is True and loop(a).sub_loops[0].roles == [
        "developer", "tester", "contrarian"]
    for subs in ((a, a), (b,), (SubLoop(sub_loop_id="a", goal="x", depends_on=["b"]),
                                SubLoop(sub_loop_id="b", goal="y", depends_on=["a"]))):
        with pytest.raises(ValidationError):
            loop(*subs)
    for bad in (dict(sub_loop_id="x-r2"), dict(goal=""), dict(roles=["boss"]),
                dict(max_attempts=0)):
        with pytest.raises(ValidationError):
            SubLoop(**{"sub_loop_id": "x", "goal": "g", **bad})
    with pytest.raises(ValidationError):
        LoopSchema(run_id=RUN, sub_loops=[])


def test_scoper_output_and_triggers():
    out = ScoperOutput(topic="t", summary="s", assumptions=["a"], risks=[],
                       loop_schema={"run_id": RUN, "sub_loops": [{"sub_loop_id": "main",
                                                                   "goal": "do it"}]})
    assert out.schema_version == 1 and out.loop_schema.sub_loops[0].max_attempts == 3
    with pytest.raises(ValidationError):
        ScoperOutput(topic="t", summary="s", loop_schema={"run_id": RUN, "sub_loops": []})
    assert {t.value for t in Trigger} == {"reenter_key", "node_offline_mid_loop",
                                          "schema_needs_approval", "retries_exhausted",
                                          "repo_setup_suggested", "review_blocked"}
