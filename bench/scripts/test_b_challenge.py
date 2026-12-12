import json

from b_challenge import feedback, unpack

from minisweagent.enhanced.repair.review import Check, EvidenceController, Kind, Status, digest
from minisweagent.enhanced.review_agent import Assessment


def test_invalid_review_message_cannot_invent_evidence():
    args = {"issue": "assert actual == expected", "control": "assert valid", "concern": "check config"}

    def response(name, arguments):
        return {"choices": [{"message": {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}}]}

    assert unpack(response("review_candidate", json.dumps(args))) == args
    for data in (
        {},
        response("other", json.dumps(args)),
        response("review_candidate", "invalid"),
        response("review_candidate", '{"concern":"without evidence"}'),
    ):
        assert not any(unpack(data).values())


def test_advisory_feedback_does_not_become_a_verdict():
    early = Assessment((), True, "Missing", actionable=False)
    assert not feedback(early, "").actionable
    suggestion = feedback(early, "verify different non-default settings")
    assert suggestion.actionable and suggestion.valid and not suggestion.checks
    assert "Unverified" in suggestion.note
    decision = EvidenceController().decide("patch", list(suggestion.checks))
    assert decision.status == Status.UNKNOWN


def test_latest_candidate_only_breaks_equal_evidence_ties():
    policy = EvidenceController(prefer_latest=True)
    policy.decide("first", [])
    policy.decide("second", [])
    assert policy.best == digest("second")
    reg = Check("stable", digest("third"), "one", "one", Status.PASS, Status.PASS, Kind.REGRESSION)
    policy.decide("third", [reg])
    policy.decide("fourth", [])
    assert policy.best == digest("third")
    policy.decide("third", [], valid=False)
    assert policy.best == digest("fourth")
