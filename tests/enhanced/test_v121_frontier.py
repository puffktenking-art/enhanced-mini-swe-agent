"""The remaining failures and the protected public result must both be explicit."""

import pytest

from minisweagent.enhanced.v121.frontier import decide

BASE = {"a": "passed", "b": "passed", "c": "passed"}
DRAFT = {"a": "passed", "b": "failed", "c": "failed"}
PARTIAL = {"a": "passed", "b": "passed", "c": "failed"}
PROOF = dict(kind="paired", base="failed", current="passed", candidate="passed")


def test_partial_requires_red_original_and_green_both_candidates():
    d = decide(BASE, DRAFT, PARTIAL, [PROOF])
    assert d.accepted and d.reason == "partial_recovery" and (d.restored, d.remaining) == (1, 1)
    assert not decide(BASE, DRAFT, PARTIAL, []).accepted
    for state in ("passed", "probe_error"):
        assert not decide(BASE, DRAFT, PARTIAL, [PROOF | {"base": state}]).accepted


def test_previous_passing_claim_is_always_protected():
    for kind in ("issue", "control", "paired"):
        for state in ("failed", "probe_error"):
            rejected = decide(BASE, DRAFT, BASE, [PROOF | dict(candidate=state, kind=kind)])
            assert not rejected.accepted and rejected.reason == "lost_check"
    assert not decide(
        BASE, DRAFT, BASE, [dict(kind="control", base="passed", current="failed", candidate="failed")]
    ).accepted


def test_no_trade_off_and_no_credit_for_disappearing_failure():
    assert not decide(BASE, DRAFT, PARTIAL | {"a": "failed"}, [PROOF]).accepted
    assert not decide(BASE, DRAFT, PARTIAL | {"c": "skipped"}, [PROOF]).accepted
    assert not decide(BASE, DRAFT, DRAFT, [PROOF]).accepted
    assert decide(BASE, DRAFT, BASE, []).accepted
    assert not decide(BASE, BASE, BASE, [PROOF | {"current": "probe_error"}]).accepted
    assert decide(BASE, BASE, BASE, [PROOF | {"current": "failed"}]).accepted


def test_invalid_results_are_not_evidence():
    with pytest.raises(ValueError):
        decide(BASE, DRAFT, {}, [])
    with pytest.raises(ValueError):
        decide(BASE, DRAFT, PARTIAL | {"a": "wrong"}, [])
    with pytest.raises(ValueError):
        decide(BASE, DRAFT, PARTIAL, [PROOF | {"candidate": "wrong"}])
