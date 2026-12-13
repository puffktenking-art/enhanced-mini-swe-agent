"""Synthetic evidence matrices for the V11 revision decision."""

from itertools import product

import pytest

from minisweagent.enhanced.v11.gate import choose

_ISSUE_FIX = {"kind": "issue", "base": "failed", "draft": "failed", "revision": "passed"}
_CONTROL_FIX = {"kind": "control", "base": "passed", "draft": "failed", "revision": "passed"}
_UNAVAILABLE = {"kind": "issue", "base": "probe_error", "draft": "probe_error", "revision": "probe_error"}


def test_visible_transitions_with_and_without_an_independent_issue_fix():
    for states in product(("passed", "failed", "skipped", "error"), repeat=3):
        before, first, after = states
        rows = {"base": {"check": before}, "draft": {"check": first}, "revision": {"check": after}}
        standalone = choose(**rows, probes=[])
        combined = choose(**rows, probes=[_UNAVAILABLE, _ISSUE_FIX])
        if before == "passed" and first == "failed" and after == "passed":
            assert standalone == combined == (True, "visible_regression_fixed")
        elif after != "passed" and (before == "passed" or first == "passed"):
            assert standalone == combined == (False, "visible_pass_lost"), states
        else:
            assert standalone == (False, "no_verified_gain"), states
            assert combined == (True, "issue_fixed"), states


@pytest.mark.parametrize(("kind", "required_base"), [("issue", "failed"), ("control", "passed")])
def test_probe_transitions_with_and_without_an_independent_visible_fix(kind: str, required_base: str):
    for states in product(("passed", "failed", "probe_error"), repeat=3):
        before, first, after = states
        probe = {"kind": kind, "base": before, "draft": first, "revision": after}
        standalone = choose(base={}, draft={}, revision={}, probes=[probe])
        assert standalone[0] == (states == (required_base, "failed", "passed")), probe
        combined = choose(base={"a": "passed"}, draft={"a": "failed"}, revision={"a": "passed"}, probes=[probe])
        protected = first == "passed" or (kind == "control" and before == "passed")
        if protected and after != "passed":
            assert not combined[0], probe
        else:
            assert combined == (True, "visible_regression_fixed"), probe


@pytest.mark.parametrize(
    ("base", "draft", "revision"),
    [
        ({"a": "passed"}, {}, {}),
        ({}, {"a": "failed"}, {}),
        ({}, {}, {"a": "passed"}),
        ({"a": "failed"}, {"b": "failed"}, {"a": "passed"}),
    ],
)
def test_missing_or_replaced_visible_nodes_cannot_be_excused_by_a_probe(base: dict, draft: dict, revision: dict):
    assert choose(base=base, draft=draft, revision=revision, probes=[_ISSUE_FIX]) == (False, "mismatched_targets")


def test_unresolved_visible_regression_outweighs_other_repairs():
    assert choose(
        base={"a": "passed", "b": "passed"},
        draft={"a": "failed", "b": "failed"},
        revision={"b": "failed", "a": "passed"},
        probes=[_ISSUE_FIX, _CONTROL_FIX],
    ) == (False, "visible_pass_lost")


def test_only_usable_evidence_counts_when_no_repository_tests_were_selected():
    rows = {"base": {}, "draft": {}, "revision": {}}
    assert choose(**rows, probes=[]) == (False, "no_verified_gain")
    assert choose(**rows, probes=[_UNAVAILABLE]) == (False, "no_verified_gain")
    assert choose(**rows, probes=[_UNAVAILABLE, _CONTROL_FIX]) == (True, "control_fixed")
    assert choose(**rows, probes=[_CONTROL_FIX, _ISSUE_FIX]) == (True, "issue_fixed")
    assert choose(**rows, probes=[_ISSUE_FIX, _CONTROL_FIX]) == (True, "issue_fixed")


def test_malformed_evidence_is_not_treated_as_an_optional_outage():
    assert choose(base={"a": "error"}, draft={"a": "skipped"}, revision={"a": "unknown"}, probes=[_ISSUE_FIX]) == (
        False,
        "invalid_visible_status",
    )
    for invalid in ({"kind": "issue"}, _ISSUE_FIX | {"kind": "other"}, _ISSUE_FIX | {"draft": "error"}):
        assert choose(base={}, draft={}, revision={}, probes=[_ISSUE_FIX, invalid]) == (False, "invalid_probe")
