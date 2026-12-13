"""Synthetic local receipts only. No provider connection or live ledger is used."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from experiments.v7.ledger import DEADLINE, MAX_UNITS, UNITS_PER_USD
from experiments.v131.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, TURN_BUDGET, Ledger131, Model131
from minisweagent.exceptions import LimitsExceeded

IDS = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    previous = tmp_path / "runs/v13/total.sqlite"
    previous.parent.mkdir(parents=True)
    with closing(sqlite3.connect(previous)) as db, db:
        db.execute("CREATE TABLE requests(cost INTEGER, reserved INTEGER)")
        db.execute("INSERT INTO requests VALUES(?,?)", (PRIOR, PRIOR))
    return tmp_path


def start(root: Path) -> Ledger131:
    return Ledger131(root, IDS, clock=lambda: DEADLINE - 1)


def blocked(ledger: Ledger131, case: str, phase: str, units: int) -> str:
    with pytest.raises(LimitsExceeded) as error:
        ledger.reserve(case, phase, units)
    return error.value.messages[-1]["extra"]["limit_reason"]


def test_repair_requires_one_settled_diagnosis_and_separate_approval(root: Path):
    ledger = start(root)
    assert blocked(ledger, "alpha", "repair", 1) == "diagnostic_required"
    with pytest.raises(ValueError, match="settled"):
        ledger.allow_repair("alpha")
    tx = ledger.reserve("alpha", "diagnose", 125_000)
    assert start(root).case_units("alpha") == 125_000
    assert blocked(start(root), "alpha", "diagnose", 1) == "unsettled"
    with pytest.raises(ValueError, match="settled"):
        ledger.allow_repair("alpha")
    ledger.settle(tx, 9_000)
    assert blocked(ledger, "alpha", "diagnose", 1) == "calls"
    assert blocked(ledger, "alpha", "repair", 1) == "diagnostic_required"
    ledger.allow_repair("alpha")
    start(root).allow_repair("alpha")
    assert blocked(ledger, "beta", "repair", 1) == "diagnostic_required"
    assert CALLS == {"diagnose": 1, "repair": 8}
    for _ in range(8):
        ledger.settle(ledger.reserve("alpha", "repair", 35_000), 7_000)
    assert start(root).case_units("alpha") == 65_000
    assert blocked(start(root), "alpha", "repair", 1) == "calls"


def test_case_limit_spans_both_phases_and_charges_uncertainty(root: Path):
    ledger = start(root)
    assert blocked(ledger, "alpha", "diagnose", CASE_CAP + 1) == "case_reservation"
    ledger.settle(ledger.reserve("alpha", "diagnose", CASE_CAP), TURN_BUDGET - 1)
    ledger.allow_repair("alpha")
    assert blocked(ledger, "alpha", "repair", CASE_CAP - TURN_BUDGET + 2) == "case_reservation"
    tx = ledger.reserve("alpha", "repair", CASE_CAP - TURN_BUDGET + 1)
    assert start(root).case_units("alpha") == CASE_CAP
    assert blocked(ledger, "alpha", "repair", 12) == "unsettled"
    with pytest.raises(ValueError, match="exceeds"):
        ledger.settle(tx, CASE_CAP)
    ledger.settle(tx, 1)
    with pytest.raises(ValueError, match="settled"):
        ledger.settle(tx, 1)
    assert start(root).case_units("alpha") == TURN_BUDGET
    assert blocked(ledger, "alpha", "repair", 1) == "turn_budget"


def test_parallel_reservations_account_for_all_pending_charges(root: Path):
    ledger = start(root)
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(ledger.reserve, i, "diagnose", BATCH_CAP // 4) for i in IDS]
    failures = [f.exception() for f in jobs if f.exception()]
    tickets = [f.result() for f in jobs if not f.exception()]
    assert len(tickets) == len(set(tickets)) == 4
    assert len(failures) == 2 and all(isinstance(e, LimitsExceeded) for e in failures)
    assert {e.messages[-1]["extra"]["limit_reason"] for e in failures} == {"project_reservation"}
    assert ledger.spent() == (PRIOR + BATCH_CAP) / UNITS_PER_USD < MAX_UNITS / UNITS_PER_USD
    assert start(root).spent() == ledger.spent()


def test_same_case_race_does_not_create_two_diagnoses(root: Path):
    ledger = start(root)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(ledger.reserve, "gamma", "diagnose", 100) for _ in range(4)]
    assert sum(f.exception() is None for f in jobs) == 1
    assert ledger.case_units("gamma") == 100 and ledger.case_units("alpha") == 0


def test_plan_prior_and_time_are_checked_again_on_reservation(root: Path):
    with pytest.raises(ValueError, match="distinct"):
        Ledger131(root, ["alpha", "alpha"])
    ledger = start(root)
    with pytest.raises(ValueError, match="plan"):
        Ledger131(root, IDS[-2:])
    with pytest.raises(ValueError, match="Unregistered"):
        ledger.reserve("other", "diagnose", 1)
    with pytest.raises(ValueError, match="Unregistered"):
        ledger.reserve("alpha", "other", 1)
    for value in (False, -1, 0, 1.1):
        with pytest.raises(ValueError, match="positive"):
            ledger.reserve("alpha", "diagnose", value)
    assert blocked(Ledger131(root, IDS, clock=lambda: DEADLINE), "beta", "diagnose", 1) == "deadline"
    with closing(sqlite3.connect(ledger.path)) as db, db:
        assert db.execute("SELECT * FROM requests").fetchall() == [(0, "previous", "import", PRIOR, PRIOR)]
        db.execute("UPDATE requests SET cost=0 WHERE id=0")
    with pytest.raises(ValueError, match="initial"):
        ledger.reserve("alpha", "diagnose", 1)
    with closing(sqlite3.connect(root / "runs/v13/total.sqlite")) as db, db:
        db.execute("UPDATE requests SET cost=NULL")
    with pytest.raises(ValueError, match="previous"):
        start(root)


def test_model_rejects_invalid_phase_and_blocks_network_before_permission(root: Path):
    ledger = start(root)
    out = root / "repair" / "alpha"
    out.mkdir(parents=True)
    with pytest.raises(ValueError, match="Unregistered"):
        Model131(out, {}, ledger, "invalid")
    assert not (out / "usage.jsonl").exists()
    repair = Model131(out, {}, ledger, "repair")
    assert repair.call_limit == 8 and repair.abort_exceptions == [Exception]
    with pytest.raises(LimitsExceeded) as error:
        repair._complete({"messages": [], "max_completion_tokens": 2048})
    assert error.value.messages[-1]["extra"]["limit_reason"] == "diagnostic_required"
    assert repair.ledger.read_bytes() == b"" and repair.calls == 0
    diagnose_out = root / "diagnose" / "alpha"
    diagnose_out.mkdir(parents=True)
    diagnose = Model131(diagnose_out, {}, ledger, "diagnose")
    assert diagnose.call_limit == 1 and diagnose.phase == "diagnose"
    with pytest.raises(LimitsExceeded) as error:
        diagnose._complete({"messages": [], "max_completion_tokens": CASE_CAP})
    assert error.value.messages[-1]["extra"]["limit_reason"] == "case_reservation"
    assert diagnose.ledger.read_bytes() == b"" and ledger.case_units("alpha") == 0
    with pytest.raises(FileExistsError):
        Model131(out, {}, ledger, "repair")
