import pytest

from minisweagent.enhanced.repair.stall import StallWindow


@pytest.mark.parametrize(("repeated", "threshold"), [(False, 14), (True, 10)])
def test_restore_does_not_reset_a_stall_but_new_evidence_does(repeated, threshold):
    window = StallWindow()
    evidence = {(0, "example"): "FAILED"}
    assert not window.observe(7, 1, evidence, active=True, repeated=repeated)
    assert window.observe(13, 1, evidence, active=True, repeated=repeated) == "warn"
    assert not window.observe(14, 1, evidence, active=False, repeated=repeated)
    assert not window.observe(15, 1, evidence, active=True, repeated=repeated)
    assert window.observe(7 + threshold, 1, evidence, active=True, repeated=repeated) == "stalled"
    evidence[1, "example"] = "PASSED"
    assert not window.observe(28, 1, evidence, active=True, repeated=repeated)
    evidence[1, "unrelated"] = "UNAVAILABLE"
    assert window.observe(28 + threshold, 1, evidence, active=True, repeated=repeated) == "stalled"
    assert not window.observe(45, 2, evidence, active=True, repeated=repeated)
    assert not window.observe(70, 2, evidence, active=False, repeated=repeated)
