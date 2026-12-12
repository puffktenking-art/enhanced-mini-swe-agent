import pytest
from b_replay import compare_node, outcome, public_nodes

from minisweagent.enhanced.repair.controller import Action
from minisweagent.enhanced.repair.review import EvidenceController, Kind, Status, digest


def test_grounded_selectors_exclude_unsafe_or_irrelevant_inputs():
    text = """#1 path/module.py:1-90 test_unrelated
#2 /tmp/tests/a.py:45 test_external
#3 tests/../../test.py:8 test_wrong
#4 tests/test_parser.py:32-51 TestHeader.test_no_args
#5 tests/test_parser.py:32 TestHeader.test_no_args
#6 test_other.py:47 test_one;echo danger
Related public test (verify): unit/test_name.py:85 test_names
Related public test (verify): unit/test_extra.py:51 test_extra
"""
    assert public_nodes(text) == ("tests/test_parser.py::TestHeader::test_no_args", "unit/test_name.py::test_names")


@pytest.mark.parametrize(
    ("rc", "log", "status"),
    [
        (0, "1 passed in 1s", Status.PASS),
        (0, "1 skipped", Status.UNKNOWN),
        (1, "FAILED x.py::test_x - failed", Status.FAIL),
        (2, "FAILED setup", Status.UNKNOWN),
        (124, "1 passed", Status.UNKNOWN),
        (1, "error", Status.UNKNOWN),
    ],
)
def test_only_evaluable_checks(rc, log, status):
    assert outcome({"returncode": rc, "output": log})["status"] == status


def test_only_new_regression_is_actionable():
    passed = {"status": "pass", "passed": 1}
    failed = {"status": "fail", "passed": 0}
    diff = "source diff"
    change = compare_node("node", passed, failed, digest(diff))
    previous = compare_node("node", failed, failed, digest(diff))
    kept = compare_node("node", passed, passed, digest(diff))
    reduced = compare_node("node", passed | {"passed": 3}, passed, digest(diff))
    assert previous.kind == Kind.SMOKE and reduced.after == Status.UNKNOWN
    assert EvidenceController().decide(diff, [change]).action == Action.PATCH
    assert EvidenceController().decide(diff, [kept], remaining=False).status == Status.UNKNOWN
    assert not EvidenceController().decide("another", [change]).verified
