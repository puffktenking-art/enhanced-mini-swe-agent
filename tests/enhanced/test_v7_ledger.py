from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from experiments.v7.ledger import DEADLINE, MAX_UNITS, UNITS_PER_USD, BudgetExhausted, Ledger


def test_history_and_crash_recovery(tmp_path: Path):
    for name in ("pair-01", "pair-02", "other"):
        directory = tmp_path / "runs" / "v7" / name / "case"
        directory.mkdir(parents=True)
        (directory / "usage.jsonl").write_text('{"cost_usd":0.02082975}\n{"cost_usd":0.01992975}\n')
    ledger = Ledger(tmp_path, clock=lambda: DEADLINE - 1)
    assert ledger.spent() == 0.081519
    request = ledger.reserve("case", "draft", UNITS_PER_USD)
    reopened = Ledger(tmp_path, clock=lambda: DEADLINE - 1)
    assert reopened.spent() == 1.081519
    reopened.settle(request, 50)
    assert ledger.spent() == 0.0815315
    with pytest.raises(ValueError):
        ledger.settle(request, 0)
    with pytest.raises(BudgetExhausted):
        ledger.reserve("case", "correction", MAX_UNITS)


def test_concurrent_workers_cannot_oversubscribe(tmp_path: Path):
    def reserve(index: int) -> int | None:
        ledger = Ledger(tmp_path, clock=lambda: DEADLINE - 1)
        try:
            return ledger.reserve(str(index), "draft", UNITS_PER_USD)
        except BudgetExhausted:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        requests = [r for r in pool.map(reserve, range(16)) if r is not None]
    ledger = Ledger(tmp_path, clock=lambda: DEADLINE - 1)
    assert len(set(requests)) == len(requests) == 10 and ledger.spent() == 10
    ledger.settle(requests[0], UNITS_PER_USD - 1)
    ledger.reserve("last", "draft", 1)
    assert ledger.spent() == 10


def test_deadline_and_invalid_charges(tmp_path: Path):
    ledger = Ledger(tmp_path, clock=lambda: DEADLINE - 1)
    with pytest.raises(ValueError):
        ledger.reserve("case", "draft", -1)
    request = ledger.reserve("case", "draft", 7)
    closed = Ledger(tmp_path, clock=lambda: DEADLINE)
    with pytest.raises(BudgetExhausted):
        closed.reserve("case", "draft", 1)
    for charge in (-1, 8):
        with pytest.raises(ValueError):
            closed.settle(request, charge)
    assert ledger.spent() == 7 / UNITS_PER_USD
    closed.settle(request, 5)
    assert ledger.spent() == 5 / UNITS_PER_USD
