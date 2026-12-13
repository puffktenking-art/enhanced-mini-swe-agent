import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from experiments.v7.ledger import DEADLINE
from experiments.v10.model import CASE_CAP, PRIOR, DevLedger, fit_request, reservation
from minisweagent.exceptions import LimitsExceeded


def test_compression_preserves_current_observations_and_tool_ids():
    request = {
        "max_completion_tokens": 2048,
        "messages": [
            {"role": "system", "content": "Keep me"},
            {"role": "user", "content": "原始问题" * 200},
            {"role": "assistant", "tool_calls": [{"id": "old"}]},
            {"role": "tool", "tool_call_id": "old", "content": "output\n" * 5000},
            {"role": "assistant", "tool_calls": [{"id": "a"}, {"id": "b"}]},
            {"role": "tool", "tool_call_id": "a", "content": "new A" * 1000},
            {"role": "tool", "tool_call_id": "b", "content": "new B" * 1000},
        ],
    }
    original = reservation(request)
    assert fit_request(request, original) is request
    fitted = fit_request(request, original - 1)
    assert reservation(fitted) < original - 1
    assert "shortened" in fitted["messages"][3]["content"]
    assert fitted["messages"][3]["tool_call_id"] == "old"
    assert fitted["messages"][:3] == request["messages"][:3] and fitted["messages"][4:] == request["messages"][4:]
    assert reservation(request) == original


def test_ledger_carries_prior_cost_and_denies_concurrent_excess(tmp_path: Path):
    prior = tmp_path / "runs/holdout30-02/total.sqlite"
    prior.parent.mkdir(parents=True)
    with sqlite3.connect(prior) as db:
        db.execute("CREATE TABLE requests(cost INTEGER,reserved INTEGER)")
        db.execute("INSERT INTO requests VALUES(NULL,?)", (PRIOR,))
    ledger = DevLedger(tmp_path, clock=lambda: DEADLINE - 1)

    def reserve(_: int) -> int | None:
        try:
            return ledger.reserve("synthetic", "v10", CASE_CAP // 4)
        except LimitsExceeded:
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        allowed = [x for x in pool.map(reserve, range(14)) if x]
    assert len(allowed) == len(set(allowed)) == 4
    with pytest.raises(LimitsExceeded) as blocked:
        ledger.reserve("synthetic", "v10", 1)
    assert blocked.value.messages[-1]["extra"]["limit_reason"] == "case_reservation"
    assert ledger.spent() == (PRIOR + CASE_CAP) / 4_000_000
    ledger.settle(allowed[0], 5)
    with pytest.raises(ValueError, match="settled"):
        ledger.settle(allowed[0], 5)
    assert DevLedger(tmp_path).spent() == (PRIOR + 3 * CASE_CAP // 4 + 5) / 4_000_000
    with pytest.raises(LimitsExceeded) as error:
        DevLedger(tmp_path, clock=lambda: DEADLINE).reserve("other", "v10", 1)
    assert error.value.messages[-1]["extra"]["limit_reason"] == "deadline"
    with sqlite3.connect(prior) as db:
        db.execute("UPDATE requests SET reserved=reserved+1")
    with pytest.raises(ValueError, match="previous"):
        ledger.reserve("other", "v10", 1)
