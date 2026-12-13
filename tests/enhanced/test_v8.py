import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from experiments.v7.ledger import MAX_UNITS, BudgetExhausted
from experiments.v8.budget import V7_UNITS, Cumulative
from experiments.v8.flow import folder, probes, qualify
from experiments.v8.freeze import predictions


@pytest.fixture
def root(tmp_path):
    old = tmp_path / "runs/v7"
    old.mkdir(parents=True)
    (old / "audit-01.json").write_text(json.dumps({"cost_totals": {"cost_usd": 1.56906975}}))
    with closing(sqlite3.connect(old / "total.sqlite")) as db, db:
        db.execute("CREATE TABLE requests (reserved INTEGER, cost INTEGER)")
        db.execute("INSERT INTO requests VALUES (?,NULL)", (V7_UNITS,))
    return tmp_path


def test_cumulative_cap_and_prior_immutability(root):
    old = root / "runs/v7/total.sqlite"
    original = old.read_bytes()
    budget = Cumulative(root, clock=lambda: 1)
    remaining = MAX_UNITS - V7_UNITS
    assert budget.available() == remaining

    def reserve(_):
        try:
            return Cumulative(root, clock=lambda: 1).reserve("case", "stage", remaining)
        except BudgetExhausted:
            return None

    with ThreadPoolExecutor(4) as workers:
        successful = [x for x in workers.map(reserve, range(6)) if x is not None]
    assert len(successful) == 1 and budget.available() == 0
    budget.settle(successful[0], remaining - 2)
    assert budget.available() == 2
    with pytest.raises(BudgetExhausted):
        budget.reserve("case", "stage", 3)
    assert old.read_bytes() == original


def test_reject_drift(root):
    old = root / "runs/v7/total.sqlite"
    with closing(sqlite3.connect(old)) as db, db:
        db.execute("INSERT INTO requests VALUES (42,NULL)")
    with pytest.raises(ValueError):
        Cumulative(root)


def test_same_controls_and_positive_evidence():
    past = {"t": "passed", "public:example": "passed", "public:contract": "failed"}
    good = past | {"public:contract": "passed"}
    assert qualify(past, past, good)
    assert qualify(good, past, good)
    assert not qualify(past, past, good | {"t": "failed"})
    assert not qualify(past, past, good | {"public:example": "probe_error"})
    assert not qualify(past, past, good | {"public:contract": "probe_error"})
    assert not qualify(past, past, {"public:contract": "passed"})
    assert not qualify(good, good, good)


def test_reviewed_programs():
    checks, reviews = probes()
    assert len(checks) == 9
    for key, program in checks.items():
        compile(program, key, "exec")
        assert "assert " in program and len(reviews[key]) > 90


@pytest.mark.parametrize("name", ["../v7", "C:/foreign", "a\\n", "r/v", "../", "", "./"])
def test_no_foreign_run_dirs(name):
    with pytest.raises(ValueError):
        folder(name)


def test_refuse_altered_or_missing_predictions(tmp_path):
    from hashlib import sha256

    patches = {str(i): b"original" for i in range(23)}
    records = [{"instance_id": k, "sha256": sha256(v).hexdigest()} for k, v in patches.items()]
    with pytest.raises(ValueError):
        predictions(tmp_path, "demo", records[:-1], patches)
    with pytest.raises(ValueError):
        predictions(tmp_path, "demo", records, patches | {"0": b"changed"})
    assert not list(tmp_path.iterdir())
