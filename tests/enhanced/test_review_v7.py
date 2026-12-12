from dataclasses import replace

import pytest

from minisweagent.enhanced.repair.controller import Action
from minisweagent.enhanced.repair.review import Check, EvidenceController, Kind, Status, digest
from minisweagent.enhanced.repair.validation import test_passed as passed

PATCH = "diff --git a/calc.py b/calc.py\n+return 2"
FIX = Check("behavior", digest(PATCH), "same", "same", Status.FAIL, Status.PASS)
FAIL = replace(FIX, after=Status.FAIL)
REG = replace(FIX, name="regression", kind=Kind.REGRESSION, before=Status.PASS)


@pytest.mark.parametrize("message", ["Ran 0 tests in 0.000s\nOK", "no tests ran", "collected 0 items"])
def test_a_success_exit_alone_does_not_prove_a_check_ran(message):
    assert not passed({"returncode": 0, "output": message})
    assert passed({"returncode": 0, "output": "Ran 2 tests in 0.005s\nOK"})


@pytest.mark.parametrize(
    ("checks", "action", "status"),
    [
        ([], Action.TEST, Status.UNKNOWN),
        ([FIX], Action.FINALIZE, Status.PASS),
        ([FAIL], Action.DIAGNOSE, Status.FAIL),
        ([replace(FAIL, wrong_value=True)], Action.PATCH, Status.FAIL),
        ([replace(FAIL, new_location="calc.py:3")], Action.SEARCH, Status.FAIL),
        ([replace(FAIL, kind=Kind.TEST_ERROR)], Action.TEST, Status.UNKNOWN),
        ([replace(FAIL, kind=Kind.ENVIRONMENT)], Action.TEST, Status.UNKNOWN),
        ([replace(FIX, before=Status.PASS)], Action.TEST, Status.UNKNOWN),
        ([replace(FIX, before=Status.UNKNOWN)], Action.TEST, Status.UNKNOWN),
        ([replace(FIX, kind=Kind.SMOKE)], Action.TEST, Status.UNKNOWN),
        ([replace(FIX, after_input="changed")], Action.TEST, Status.UNKNOWN),
        ([replace(FIX, candidate="previous")], Action.TEST, Status.UNKNOWN),
        ([REG], Action.TEST, Status.UNKNOWN),
        ([FIX, replace(REG, after=Status.FAIL)], Action.PATCH, Status.FAIL),
        ([FIX, replace(REG, after=Status.FAIL, before=Status.UNKNOWN)], Action.TEST, Status.UNKNOWN),
        ([FIX, replace(FAIL, name="other")], Action.DIAGNOSE, Status.FAIL),
        ([FIX, replace(FAIL, name="setup", kind=Kind.ENVIRONMENT)], Action.FINALIZE, Status.PASS),
    ],
)
def test_visible_evidence_routes(checks, action, status):
    result = EvidenceController().decide(PATCH, checks)
    assert (result.action, result.status) == (action, status)
    assert result.verified == (status == Status.PASS)
    assert result.candidate == digest(PATCH)


def test_requires_coverage_of_every_behavior_and_mandatory_regression():
    control = EvidenceController(requirements=frozenset({"issue", "edge"}), regressions=frozenset({"regression"}))
    assert control.decide(PATCH, [FIX]).missing == ("edge", "regression")
    edge = replace(FIX, name="edge-test", requirement="edge")
    assert control.decide(PATCH, [FIX, edge]).missing == ("regression",)
    assert control.decide(PATCH, [FIX, edge, REG], remaining=False).verified
    result = control.decide(PATCH, [FIX, edge, replace(REG, after=Status.FAIL)], rollback_to="previous")
    assert result.action == Action.ROLLBACK and result.target == "previous"
    assert not result.verified and not control.best


def test_only_valid_candidates_can_be_preserved_without_confirmation():
    control = EvidenceController()
    assert control.decide("", [], located=False).action == Action.SEARCH
    assert control.decide("", []).action == Action.PATCH
    assert control.decide(PATCH, [FIX], valid=False).action == Action.PATCH
    assert not control.best
    assert control.decide(PATCH, [REG]).status == Status.UNKNOWN
    final = control.decide(PATCH + "x", [], valid=False, remaining=False)
    assert final.action == Action.STOP and final.target == digest(PATCH)
    assert not final.verified
    assert control.decide(PATCH, [FAIL], remaining=False).target == ""


def test_no_duplicate_retrieval_and_no_stop_after_real_progress():
    control = EvidenceController()
    first = replace(FAIL, new_location="calc.py:3")
    assert control.decide(PATCH, [first]).location == first.new_location
    assert control.decide(PATCH, [first]).action == Action.DIAGNOSE
    second = replace(first, new_location="format.py:4")
    assert control.decide(PATCH, [second]).action == Action.SEARCH
    third = replace(first, new_location="types.py:5")
    assert control.decide(PATCH, [third]).action == Action.DIAGNOSE
    assert control.decide(PATCH, [first]).action == Action.STOP
    assert control.decide(PATCH, [FIX]).verified


def test_different_candidate_state_resets_failure_limit_and_ignores_stale_pass():
    control = EvidenceController(max_repeated=2)
    assert not control.decide(PATCH, [FAIL]).verified
    other = PATCH + "x"
    current = replace(FAIL, candidate=digest(other))
    assert control.decide(other, [FIX, current]).action == Action.DIAGNOSE
    assert control.decide(other, [current]).action == Action.STOP
    assert control.decide(other, [replace(current, after_input="new")]).status == Status.UNKNOWN
    assert control.decide(other, [replace(FIX, candidate=digest(other))]).verified


def test_reordering_evidence_does_not_defeat_the_limit():
    control = EvidenceController(max_repeated=2)
    assert control.decide(PATCH, [FAIL, REG]).action == Action.DIAGNOSE
    assert control.decide(PATCH, [REG, FAIL]).action == Action.STOP
    assert control.decide(PATCH, [FIX, REG]).action == Action.FINALIZE
