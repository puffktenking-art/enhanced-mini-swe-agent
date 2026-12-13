"""The extra recovery path must have useful and complete independent evidence."""

import pytest

from experiments.v132.replay import judgment


@pytest.mark.parametrize(
    ("before", "after", "allowed"),
    [
        (["passed", "failed"], ["passed", "failed"], True),
        (["passed", "skipped"], ["passed", "passed"], True),
        (["passed", "failed"], ["passed", "error"], False),
        (["passed", "error"], ["passed", "passed"], False),
        (["failed", "skipped"], ["passed", "passed"], False),
        (["passed", "failed"], ["skipped", "passed"], False),
        (["passed", "failed"], ["failed", "passed"], False),
    ],
)
def test_keep_every_healthy_pass_and_reject_unusable_evidence(before, after, allowed):
    base, candidate = [dict(zip(["left", "right"], values, strict=True)) for values in (before, after)]
    result = judgment(base, candidate)
    assert result["allowed"] is allowed and result["protected"] == before.count("passed")


def test_disjoint_test_runs_are_not_comparable():
    with pytest.raises(ValueError):
        judgment({"a": "passed", "b": "skipped"}, {"a": "passed", "c": "passed"})
