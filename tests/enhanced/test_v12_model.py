"""Only synthetic SQLite ledgers and local request sizing. No model queries."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from experiments.v7.ledger import DEADLINE, UNITS_PER_USD
from experiments.v7.model import MODEL, OUTPUT_LIMIT
from experiments.v10.model import fit_request, reservation
from experiments.v11.model import ReviewModel
from experiments.v12.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, SECONDS, WitnessLedger, WitnessModel
from minisweagent.agents.default import DefaultAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.exceptions import LimitsExceeded


@pytest.fixture
def prior(tmp_path: Path) -> Path:
    path = tmp_path / "runs/v11/total.sqlite"
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE requests(reserved INTEGER NOT NULL, cost INTEGER)")
        db.executemany("INSERT INTO requests VALUES (?,?)", [(PRIOR - 725, PRIOR - 725), (900, 725)])
    return path


def ledger_for(root: Path) -> WitnessLedger:
    return WitnessLedger(root, clock=lambda: DEADLINE - 600, allowed={"sample"})


def test_missing_history_is_never_created(tmp_path: Path):
    with pytest.raises(sqlite3.OperationalError):
        ledger_for(tmp_path)
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize(
    ("statement", "values"),
    [
        ("UPDATE requests SET cost=? WHERE cost=725", (724,)),
        ("INSERT INTO requests VALUES (?,NULL)", (10,)),
        ("UPDATE requests SET reserved=?,cost=NULL WHERE cost=725", (725,)),
    ],
)
def test_prior_must_be_settled_at_startup_and_every_reservation(
    tmp_path: Path, prior: Path, statement: str, values: tuple
):
    ledger = ledger_for(tmp_path)
    with closing(sqlite3.connect(prior)) as db, db:
        db.execute(statement, values)
    with pytest.raises(ValueError, match="V11 balance"):
        ledger.reserve("sample", "v12", 1)
    with pytest.raises(ValueError, match="V11 balance"):
        ledger_for(tmp_path)
    assert ledger.spent() == PRIOR / UNITS_PER_USD


def test_parallel_reservations_persist_and_settle_once(tmp_path: Path, prior: Path):
    original = prior.read_bytes()
    ledger = ledger_for(tmp_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(ledger.reserve, "sample", "v12", CASE_CAP // 4) for _ in range(12)]
    accepted = [job.result() for job in jobs if job.exception() is None]
    blocked = [job.exception() for job in jobs if job.exception()]
    assert len(set(accepted)) == 4 and len(blocked) == 8
    assert all(
        isinstance(exc, LimitsExceeded) and exc.messages[0]["extra"]["limit_reason"] == "case_reservation"
        for exc in blocked
    )
    assert ledger.spent() == (PRIOR + CASE_CAP) / UNITS_PER_USD
    with pytest.raises(ValueError, match="reservation"):
        ledger.settle(accepted[0], CASE_CAP // 4 + 1)
    ledger.settle(accepted[0], 10)
    with pytest.raises(ValueError, match="settled"):
        ledger.settle(accepted[0], 0)
    reopened = ledger_for(tmp_path)
    assert reopened.path == tmp_path / "runs/v12/total.sqlite"
    assert reopened.spent() == (PRIOR + CASE_CAP * 3 // 4 + 10) / UNITS_PER_USD
    assert prior.read_bytes() == original


def test_batch_limit_applies_across_cases_including_unsettled_calls(tmp_path: Path, prior: Path):
    cases = [f"synthetic-{i}" for i in range(25)]
    ledger = WitnessLedger(tmp_path, allowed=cases, clock=lambda: DEADLINE - 600)
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [pool.submit(ledger.reserve, case, "v12", CASE_CAP) for case in cases]
    blocked = [job.exception() for job in jobs if job.exception()]
    assert len(blocked) == 2
    assert all(
        isinstance(exc, LimitsExceeded) and exc.messages[0]["extra"]["limit_reason"] == "project_reservation"
        for exc in blocked
    )
    assert PRIOR / UNITS_PER_USD == 6.47539275 and CASE_CAP / UNITS_PER_USD == 0.14
    assert ledger.spent() == BATCH_CAP / UNITS_PER_USD == 9.69539275


def test_count_deadline_phase_and_opening_balance_survive_reopening(tmp_path: Path, prior: Path):
    ledger = ledger_for(tmp_path)
    for args in [("unknown", "v12", 1), ("sample", "v11", 1), ("sample", "v12", True), ("sample", "v12", 0)]:
        with pytest.raises(ValueError, match="reservation"):
            ledger.reserve(*args)
    for _ in range(20):
        ledger.settle(ledger.reserve("sample", "v12", 1), 0)
    with pytest.raises(LimitsExceeded) as blocked:
        ledger_for(tmp_path).reserve("sample", "v12", 1)
    assert blocked.value.messages[0]["extra"]["limit_reason"] == "calls"
    with pytest.raises(LimitsExceeded) as late:
        WitnessLedger(tmp_path, clock=lambda: DEADLINE, allowed={"sample"}).reserve("sample", "v12", 1)
    assert late.value.messages[0]["extra"]["exit_status"] == "TimeExceeded"
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute("UPDATE requests SET cost=1 WHERE id=0")
    with pytest.raises(ValueError, match="opening balance"):
        ledger.reserve("sample", "v12", 1)
    with pytest.raises(ValueError, match="opening balance"):
        ledger_for(tmp_path)


def test_fit_uses_prior_charges_and_pending_reservations_without_importing_them_into_model_stats(
    tmp_path: Path, prior: Path
):
    request = {
        "model": MODEL,
        "max_completion_tokens": OUTPUT_LIMIT,
        "messages": [
            {"role": "user", "content": "sample"},
            {"role": "assistant", "content": "inspect"},
            {"role": "tool", "content": "earlier " * 1600},
            {"role": "assistant", "content": "continue"},
            {"role": "tool", "content": "latest " * 100},
        ],
    }
    compact = fit_request(request, 0)
    full, reduced = reservation(request), reservation(compact)
    assert reduced < full < CASE_CAP
    ledger = ledger_for(tmp_path)
    ledger.settle(ledger.reserve("sample", "v12", CASE_CAP - full + 10), CASE_CAP - full)
    assert ledger.fit("sample", request) == request
    out = tmp_path / "review" / "sample"
    out.mkdir(parents=True)
    start = time.monotonic()
    model = WitnessModel(out, {}, ledger)
    assert start + SECONDS <= model.deadline <= time.monotonic() + SECONDS
    assert model.phase == "v12" and model.call_limit == CALLS == 20 and SECONDS == 360
    assert model.abort_exceptions == [Exception] and WitnessModel.complete_json is ReviewModel.complete_json
    agent = DefaultAgent(
        model, LocalEnvironment(cwd=str(out)), system_template="system", instance_template="{{ task }}"
    )
    assert agent.model is model and model.config.model_name == f"openai/{MODEL}"
    pending = ledger.reserve("sample", "v12", full - reduced)
    assert model.budget.fit(model.case, request) == compact
    ledger.settle(pending, full - reduced)
    assert model.budget.fit(model.case, request) == compact
    ledger.reserve("sample", "v12", 1)
    with pytest.raises(LimitsExceeded) as exhausted:
        model.budget.fit(model.case, request)
    assert exhausted.value.messages[0]["extra"]["limit_reason"] == "case_reservation"
    assert model.spent == 0 and model.calls == 0 and model.ledger.read_bytes() == b""
    with pytest.raises(FileExistsError):
        WitnessModel(out, {}, ledger)
