import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from experiments.v7.ledger import DEADLINE, MAX_UNITS, UNITS_PER_USD
from experiments.v10.model import CALLS, CASE_CAP
from experiments.v13.model import ARM_CAP, ARMS, PRIOR, TURN_BUDGET, Ledger13, Model13
from minisweagent.exceptions import LimitsExceeded

IDS = ["alpha", "beta", "gamma", "delta", "epsilon"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    previous = tmp_path / "runs/holdout30-03/total.sqlite"
    previous.parent.mkdir(parents=True)
    with closing(sqlite3.connect(previous)) as db, db:
        db.execute("CREATE TABLE requests(cost INTEGER, reserved INTEGER)")
        db.execute("INSERT INTO requests VALUES(?,?)", (PRIOR, PRIOR))
    return tmp_path


def start(root: Path) -> Ledger13:
    return Ledger13(root, IDS, clock=lambda: DEADLINE - 1)


def denied(ledger: Ledger13, case: str, phase: str, units: int) -> str:
    with pytest.raises(LimitsExceeded) as error:
        ledger.reserve(case, phase, units)
    return error.value.messages[-1]["extra"]["limit_reason"]


def test_arm_isolation_with_reservations_and_soft_limit(root: Path):
    ledger = start(root)
    first = ledger.reserve("alpha", "member-a", CASE_CAP)
    assert ledger.spent() == (PRIOR + CASE_CAP) / UNITS_PER_USD
    with pytest.raises(ValueError, match="exceeds"):
        ledger.settle(first, CASE_CAP + 1)
    ledger.settle(first, TURN_BUDGET - 1)
    assert denied(ledger, "alpha", "member-a", CASE_CAP - TURN_BUDGET + 2) == "case_reservation"
    second = ledger.reserve("alpha", "member-a", CASE_CAP - TURN_BUDGET + 1)
    ledger.settle(second, 1)
    with pytest.raises(ValueError, match="settled"):
        ledger.settle(second, 0)
    assert denied(start(root), "alpha", "member-a", 1) == "turn_budget"
    assert start(root).reserve("alpha", "control", 10) > second
    assert denied(start(root), "alpha", "control", 20) == "unsettled"
    assert ledger.spent() == (PRIOR + TURN_BUDGET + 10) / UNITS_PER_USD


def test_parallel_reservations_cannot_overrun_either_pool(root: Path):
    ledger = start(root)
    amount = ARM_CAP // 4

    def request(job: tuple[str, str]) -> tuple[str, int, str]:
        case, arm = job
        try:
            return arm, ledger.reserve(case, arm, amount), ""
        except LimitsExceeded as error:
            return arm, 0, error.messages[-1]["extra"]["limit_reason"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(request, [(case, arm) for case in IDS for arm in ARMS]))
    assert [reason for _, _, reason in results if reason] == ["arm_reservation"] * 2
    assert len({ticket for _, ticket, _ in results if ticket}) == 8
    assert all(sum(1 for group, ticket, _ in results if group == arm and ticket) == 4 for arm in ARMS)
    assert start(root).spent() == (PRIOR + 2 * ARM_CAP) / UNITS_PER_USD < MAX_UNITS / UNITS_PER_USD


def test_registration_deadline_and_failure_closed_on_changed_balance(root: Path):
    with pytest.raises(ValueError, match="distinct"):
        Ledger13(root, ["alpha", "alpha"])
    ledger = start(root)
    with pytest.raises(ValueError, match="plan"):
        Ledger13(root, IDS[:-1])
    with pytest.raises(ValueError, match="Unregistered"):
        ledger.reserve("other", "control", 1)
    with pytest.raises(ValueError, match="Unregistered"):
        ledger.reserve("alpha", "comparison", 1)
    for value in (False, -1, 0, 1.2):
        with pytest.raises(ValueError, match="positive integer"):
            ledger.reserve("beta", "control", value)
    assert denied(Ledger13(root, IDS, clock=lambda: DEADLINE), "beta", "control", 1) == "deadline"
    for _ in range(CALLS):
        ledger.settle(ledger.reserve("alpha", "control", 20), 1)
    assert denied(start(root), "alpha", "control", 1) == "calls"
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute("UPDATE requests SET cost=0 WHERE id=0")
    with pytest.raises(ValueError, match="initial"):
        ledger.reserve("beta", "control", 1)
    with closing(sqlite3.connect(root / "runs/holdout30-03/total.sqlite")) as db, db:
        db.execute("UPDATE requests SET cost=NULL")
    with pytest.raises(ValueError, match="previous"):
        start(root)


def test_model_checks_identity_before_creating_receipts_and_denies_oversized_call(root: Path):
    ledger = start(root)
    out = root / "member-a" / "alpha"
    out.mkdir(parents=True)
    with pytest.raises(ValueError, match="Unregistered"):
        Model13(out, {}, ledger, "invalid")
    assert not (out / "usage.jsonl").exists()
    model = Model13(out, {}, ledger, "member-a")
    assert model.phase == "member-a" and model.case == "alpha" and model.call_limit == CALLS
    assert model.abort_exceptions == [Exception]
    with pytest.raises(LimitsExceeded) as error:
        model._complete({"messages": [], "max_completion_tokens": CASE_CAP})
    assert error.value.messages[-1]["extra"]["limit_reason"] == "case_reservation"
    assert model.calls == model.compactions == model._units == 0
    assert model.ledger.read_bytes() == b"" and ledger.spent() == PRIOR / UNITS_PER_USD
    with pytest.raises(FileExistsError):
        Model13(out, {}, ledger, "member-a")
