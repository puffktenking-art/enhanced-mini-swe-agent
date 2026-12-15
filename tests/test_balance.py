import pytest

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.verification_lite.balance import comparable_incumbent, outdated_probe
from a7lite.verification_lite.evidence import EvidenceStore
from a7lite.workspace import digest

BASE = "manual,behavior,p21,a_lite,lean"
GOOD = {"status": "pass", "returncode": 0, "output": ""}


def failure(line):
    return {"status": "fail", "returncode": 1,
            "output": f'Traceback (most recent call last):\n  File "probe.py", line {line}, in <module>\nAssertionError'}


OLD = "import numpy as np\nfrom pkg import calculate\nout = calculate(11, scale=1)\nassert np.isnan(out)\nassert calculate(1) == 1"
ISSUE = "import numpy as np\nfrom pkg import calculate\nout = calculate(11, scale=1)\nassert out == 0"
CONTROL = "tests/test_pkg.py::test_calculate"
EDGE = "from pkg import calculate\nassert calculate(10, scale=1) == 0"


class OfflineModel:
    calls = 12
    cap = 1.0
    reserved = 0.10


def make(tmp_path):
    events = []

    def runner(_task, patch, kind, body, _seconds):
        if body == OLD:
            return failure(4 if patch else 5)
        if body in (ISSUE, EDGE) and not patch:
            return failure(4 if body == ISSUE else 2)
        return GOOD

    files = {
        "pkg.py": "def calculate(x, scale=2):\n    return x * scale\n",
        "tests/test_pkg.py": "from pkg import calculate\n\ndef test_calculate():\n    assert calculate(9) == 18\n",
    }
    agent = Agent({"repo": "pkg", "problem_statement": "calculate(11, scale=1) should be zero."},
                  files, {"seconds": 600, "max_checks": 8, "max_steps": 22},
                  "full", OfflineModel(), tmp_path, lambda e, **d: events.append((e, d)),
                  runner=runner, variant="v2-diff", enable=BASE+",balance")
    return agent, events


def check(agent, body, role="issue", kind="probe"):
    return agent.dispatch("check", {"kind": kind, "body": body, "role": role})


def edit(agent):
    return agent.dispatch("edit", {"path": "pkg.py", "old": "    return x * scale",
                                  "new": "    if x >= 10:\n        return 0\n    return x * scale"})


def test_stage_composes_and_rejects_without_lean():
    assert resolve("v2-diff", "full", BASE + ",balance") == resolve("v2-diff", "full", BASE) | {"balance"}
    with pytest.raises(ValueError, match="requires lean"):
        resolve("v2-diff", "full", BASE.replace("lean", "balance"))


def test_superseded_oracle_requires_same_input_and_failure_position():
    assert outdated_probe(OLD, failure(5), ISSUE, failure(4))
    assert not outdated_probe(OLD, failure(4), ISSUE, failure(4))
    assert not outdated_probe(OLD, failure(5), ISSUE.replace("11", "12"), failure(4))
    assert not outdated_probe(OLD, failure(5), ISSUE.replace("== 0", "== 99"), failure(5))


def test_boundary_requires_matching_settings_and_grants_one_window(tmp_path):
    a, log = make(tmp_path)
    assert check(a, OLD)["classification"] == "REPRODUCED"
    check(a, ISSUE)
    check(a, CONTROL, "control", "pytest")
    assert "x >= 10" in edit(a)["check_hint"]
    assert check(a, ISSUE)["classification"] == "FIXED"
    check(a, CONTROL, "control", "pytest")
    assert a.status() == "VERIFIED"
    result = a.dispatch("submit", {})
    assert result["evidence"]["classification"] == "BOUNDARY_UNCHECKED"
    assert "scale=1" in result["evidence"]["boundary"]
    assert not a.done and a.request_limit == a.model.request_limit == 25 and a.checks.limit == 11
    assert (digest(a.ws.diff()), "probe", OLD) not in a.checks.cache
    assert "superseded_probe" in [name for name, _ in log]
    assert check(a, EDGE)["classification"] == "FIXED"
    assert a.dispatch("submit", {}) == "Submitted"
    assert [name for name, _ in log].count("repair_window") == 1


def test_existing_boundary_pair_avoids_extra_window(tmp_path):
    a, _ = make(tmp_path)
    edit(a)
    check(a, ISSUE)
    check(a, EDGE)
    check(a, CONTROL, "control", "pytest")
    assert a.dispatch("submit", {}) == "Submitted"
    assert a.request_limit == 22 and a.checks.limit == 8


def test_choose_only_a_verified_snapshot_on_comparable_tests():
    evidence = EvidenceStore()

    def store(sha, body, role, classification):
        evidence.record(sha, role, "pytest", body, {"classification": classification, "valid": True,
                                                   "signature": classification, "summary": classification})

    store("old", "issue", "issue", "FIXED")
    store("old", "control", "control", "CONTROL_PASS")
    store("new", "issue", "issue", "FIXED")
    store("new", "control", "control", "REGRESSION")
    assert comparable_incumbent([("v1", "old"), ("v2", "new")], evidence, "new") == "v1"
    store("new", "another_issue", "issue", "FIXED")
    assert comparable_incumbent([("v1", "old"), ("v2", "new")], evidence, "new") is None
