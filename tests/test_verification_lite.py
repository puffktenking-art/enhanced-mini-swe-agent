import json
import time

from a7lite.agent import Agent
from a7lite.features import ARMS, resolve
from a7lite.verification import Checks
from a7lite.verification_lite import (
    CONTROL_PASS,
    ENV_ERROR,
    FIXED,
    INVALID_TEST,
    PARTIAL,
    PATCH_FAILURE,
    REGRESSION,
    RETRY,
    UNVERIFIED,
    VERIFIED,
    FeedbackCompressor,
    classify_pair,
    detect_probe_stages,
    evaluate_submission,
    preflight_check,
)
from a7lite.workspace import Workspace


def ignore(*args, **kwargs):
    pass


class Stub:
    calls = 0


def test_ablation_arms_preserve_existing_and_wire_lite46():
    assert "v2-qual" in ARMS
    assert "v2-diff" in ARMS
    assert "v2-lite46" in ARMS
    assert resolve("hybrid-v2", "full") == {"rank", "focus", "links", "trace", "followup", "hybrid-v2"}
    assert resolve("v2-qual", "full") == resolve("hybrid-v2", "full") | {"qualify"}
    assert resolve("v2-diff", "full") == resolve("v2-qual", "full") | {"diff_verify", "evidence_lite"}
    assert resolve("v2-lite46", "full") == resolve("v2-diff", "full") | {"auto_submit"}
    assert resolve("v2-lite46", "search") == {"rank", "focus", "links", "trace", "hybrid-v2"}
    assert resolve("v2-lite46", "full", disable="auto_submit") == resolve("v2-diff", "full")


def test_qualification_rejects_missing_pytest_path_and_keeps_runs_zero(tmp_path):
    files = {
        "pkg/mod.py": "def fn(x):\n    return x\n",
        "tests/unittest_mod.py": "def test_ok():\n    assert True\n",
    }
    task = {"repo": "pkg", "problem_statement": "fn() fails"}
    cfg = dict(seconds=120, max_steps=10, max_checks=6)
    calls = []

    def runner(t, patch, kind, body, sec):
        calls.append((kind, body))
        return {"status": "pass", "output": "1 passed", "returncode": 0}

    agent = Agent(task, files, cfg, "full", Stub(), tmp_path, ignore, runner, variant="v2-qual")
    agent.dispatch("edit", {"path": "pkg/mod.py", "old": "return x", "new": "return x + 1"})
    res = agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_missing.py"})
    assert res["qualified"] is False
    assert res["classification"] == INVALID_TEST
    assert "tests/test_missing.py" in res["rejected_reason"]
    assert calls == []
    assert agent.checks.runs == 0


def test_qualification_detects_probe_construction_and_marshmallow_data_errors(tmp_path):
    files = {
        "pkg/mod.py": "def dump(x):\n    return {'a': x}\n",
        "tests/test_mod.py": "def test_ok():\n    assert True\n",
    }
    task = {"repo": "pkg", "problem_statement": "dump() fails"}
    cfg = dict(seconds=120, max_steps=10, max_checks=8)
    followups = []

    def event(cat, **fields):
        if cat == "followup":
            followups.append(fields)

    def runner(_t, patch, kind, body, _sec):
        if ".data" in body:
            return {
                "status": "fail",
                "output": (
                    'Traceback (most recent call last):\n'
                    '  File "probe.py", line 4, in <module>\n'
                    "    assert res.data == {'a': 1}\n"
                    "AttributeError: 'dict' object has no attribute 'data'"
                ),
                "returncode": 1,
            }
        if "missing_arg" in body:
            return {
                "status": "fail",
                "output": (
                    'Traceback (most recent call last):\n'
                    '  File "probe.py", line 3, in <module>\n'
                    "    Elem(1, 2)\n"
                    "TypeError: Elem.__new__() missing 1 required positional argument: 'is_little_endian'"
                ),
                "returncode": 1,
            }
        if kind == "pytest":
            return {"status": "pass", "output": "5 passed", "returncode": 0}
        return {"status": "pass" if patch else "fail", "output": "AssertionError: bad" if not patch else "ok", "returncode": 0 if patch else 1}

    agent = Agent(task, files, cfg, "full", Stub(), tmp_path, event, runner, variant="v2-lite46")
    agent.dispatch("edit", {"path": "pkg/mod.py", "old": "{'a': x}", "new": "{'a': x + 1}"})

    r1 = agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import pkg.mod\nres = pkg.mod.dump(1)\nassert res.data == {'a': 1}"})
    r2 = agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import pkg.mod\n# missing_arg\nassert pkg.mod.dump(1)"})
    assert r1["qualified"] is False
    assert r2["qualified"] is False
    assert followups == []

    # Valid issue + control pass after invalid tests must reach VERIFIED and auto-submit cleanly.
    r3 = agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import pkg.mod\nassert pkg.mod.dump(1) == {'a': 2}"})
    assert r3["classification"] == FIXED
    assert r3["submission_policy"]["state"] == PARTIAL
    assert agent.done is False

    r4 = agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_mod.py"})
    assert r4["classification"] == CONTROL_PASS
    assert r4["verdict"] == VERIFIED
    assert r4["auto_submitted"] is True
    assert agent.done is True
    assert agent.status() == VERIFIED


def test_differential_distinguishes_patch_failure_regression_and_compresses():
    valid_fail = {
        "status": "fail",
        "output": 'File "/testbed/pkg/mod.py", line 10, in fn\nAssertionError: expected 2 got 1',
        "returncode": 1,
    }
    res1 = classify_pair("probe", "import pkg\nassert pkg.fn() == 2", "issue", valid_fail, valid_fail)
    assert res1["classification"] == PATCH_FAILURE
    assert res1["valid"] is True

    base_pass = {"status": "pass", "output": "10 passed", "returncode": 0}
    reg_fail = {"status": "fail", "output": "1 failed, 9 passed\nAssertionError: broken", "returncode": 1}
    res2 = classify_pair("pytest", "tests/test_mod.py", "control", base_pass, reg_fail)
    assert res2["classification"] == REGRESSION
    assert res2["retry_action"] == "fix_patch"

    timeout_res = {"status": "timeout", "output": "Timed out", "returncode": 124}
    res3 = classify_pair("pytest", "tests/test_mod.py", "control", base_pass, timeout_res)
    assert res3["classification"] == ENV_ERROR

    comp = FeedbackCompressor()
    assert comp.annotate(res1) is None
    repeat_note = comp.annotate(res1)
    assert repeat_note and "repeated x2" in repeat_note


def test_paired_budget_guard_prevents_orphan_base_run(tmp_path):
    files = {"pkg/mod.py": "def fn():\n    return 1\n", "tests/test_mod.py": "def test_ok():\n    assert True\n"}
    checks = Checks({"repo": "pkg"}, 3, time.monotonic() + 60, ignore,
                    runner=lambda *a: {"status": "pass" if a[1] or a[2] == "pytest" else "fail", "output": "ok", "returncode": 0},
                    repo_files=files, lite_qualify=True, lite_diff=True, lite_evidence=True)
    # 2 runs for cached issue check -> 1 check remaining.
    checks.run("diff", "probe", "import pkg\nassert pkg.fn() == 1", "issue")
    assert checks.runs == 2

    # Uncached control pair needs 2 runs when only 1 remains -> blocked without spending check #3 on base.
    try:
        checks.run("diff", "pytest", "tests/test_mod.py", "control")
        assert False, "Expected paired budget guard to refuse orphan base check"
    except ValueError as exc:
        assert "Insufficient check budget" in str(exc)
    assert checks.runs == 2


def test_submission_policy_and_snapshot_fallback_block_regressions(tmp_path):
    files = {"pkg/mod.py": "x = 1\n", "tests/test_mod.py": "def test_ok():\n    assert True\n"}
    task = {"repo": "pkg", "problem_statement": "x wrong"}
    cfg = dict(seconds=120, max_steps=10, max_checks=8)

    def runner(_t, patch, kind, _body, _sec):
        if "x = 3" in patch and kind == "pytest":
            return {"status": "fail", "output": "1 failed\nAssertionError: regression", "returncode": 1}
        if kind == "pytest":
            return {"status": "pass", "output": "3 passed", "returncode": 0}
        return {"status": "pass" if "x = 2" in patch or "x = 3" in patch else "fail", "output": "ok" if patch else "AssertionError", "returncode": 0 if patch else 1}

    agent = Agent(task, files, cfg, "full", Stub(), tmp_path, ignore, runner, variant="v2-diff")
    agent.dispatch("edit", {"path": "pkg/mod.py", "old": "x = 1", "new": "x = 2"})
    agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import pkg\nassert pkg.x == 2"})
    agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_mod.py"})
    assert agent.status() == VERIFIED

    # Worse snapshot introduces a regression on tests/test_mod.py
    agent.dispatch("edit", {"path": "pkg/mod.py", "old": "x = 2", "new": "x = 3"})
    r_bad = agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_mod.py"})
    assert r_bad["classification"] == REGRESSION
    assert agent.status() == "FAILED"

    agent.select()
    assert agent.ws.active == "v1"
    assert agent.status() == VERIFIED

    pol = evaluate_submission(
        {"issue_fixed": 0, "control_passed": 0, "regressions": 0, "valid_failures": 0, "invalid_tests": 1},
        has_patch=True,
        remaining_checks=0,
    )
    assert pol["state"] == UNVERIFIED

    stages = detect_probe_stages("# Stage 1: Setup\nimport pkg\n# Exercise\nx = pkg.fn()\n# Assert\nassert x == 1\n")
    assert stages["assert"] == [6]
    ok, _ = preflight_check("probe", "import pkg\nassert pkg.fn() == 2", allowed_packages={"pkg"})
    assert ok is True
