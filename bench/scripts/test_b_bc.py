import pytest
from b_trial import MODES, limits_for

from minisweagent.enhanced.guidance import ADAPTIVE, DYNAMIC, LIGHT


def test_ablations_and_matched_primary_limits():
    assert [MODES["E" + str(i)] for i in range(5)] == [None, "V1", LIGHT, ADAPTIVE, DYNAMIC]
    assert {limits_for(f"E{i}") for i in range(5)} == {(250, 600_000_000)}
    assert {limits_for(k) for k in ("mini", "SWE-agent", "B-Loop", "C", "BC-Trace", "BC-Current", "ABC-Check")} == {
        (40, 300_000_000)
    }


def test_only_exact_revision_checks_contribute():
    pytest.importorskip("minisweagent.enhanced.patch")
    from b_bc import active_checks
    from minisweagent.enhanced.patch.visible_check import check_id

    keys = ["python -c 'assert issue()'", "python -m pytest -q tests/test_thing.py"]
    issue, control = map(check_id, keys)
    checks = {"reproduction": (keys[0], "native"), "regression": (keys[1], "native")}
    outcomes = {(0, issue): "FAILED", (1, issue): "PASSED", (0, control): "PASSED", (2, control): "FAILED"}
    assert active_checks(1, checks, outcomes)["reproduction"]["current"] == "PASSED"
    current = active_checks(2, checks, outcomes)
    assert current["reproduction"]["current"] is None
    assert current["regression"]["original"] == "PASSED" and current["regression"]["current"] == "FAILED"
