"""Development cohort selection uses the actual next-request cutoff, independent of outcomes."""

import pytest

from experiments.v13.cohort import diagnostic
from experiments.v13.model import TURN_BUDGET


def records(costs: list[int]) -> list[dict]:
    return [
        {
            "call": i + 1,
            "status": "ok",
            "phase": "v10",
            "input_tokens": v,
            "output_tokens": 0,
            "cumulative_usd": 3 * sum(costs[: i + 1]) / 4_000_000,
        }
        for i, v in enumerate(costs)
    ]


def metadata(costs: list[int], **checkpoint) -> dict:
    return {
        "cost_usd": 3 * sum(costs) / 4_000_000,
        "calls": len(costs),
        "checkpoints": {"changes": 1, "status": "valid", "step": 2} | checkpoint,
    }


def test_crossing_on_final_call_and_recorded_checkpoint_inside_prefix():
    n = TURN_BUDGET // 3 + 1
    assert diagnostic(metadata([n]), records([n]))["reason"] == "complete"
    early = [n - 1, 3, 4000]
    info = diagnostic(metadata(early), records(early))
    assert info["cutoff"] == 2 and info["reason"] == "last_change_within_cutoff" and not info["selected"]
    late = diagnostic(metadata(early, step=3, changes=2), records(early))
    assert late["selected"] and late["reason"] == "last_change_after_cutoff"
    missing = diagnostic(metadata(early, status="unsafe"), records(early))
    assert missing["selected"] and missing["reason"] == "no_final_checkpoint"


def test_eligibility_rejects_changed_cost_and_out_of_order_history():
    costs = [2000, 4000, 5000]
    history = records(costs)
    with pytest.raises(ValueError, match="receipt"):
        diagnostic(metadata(costs), history[::-1])
    history[1]["input_tokens"] += 1
    with pytest.raises(ValueError, match="running total"):
        diagnostic(metadata(costs), history)
    with pytest.raises(ValueError, match="development total"):
        diagnostic(metadata(costs), records(costs)[:-1])
