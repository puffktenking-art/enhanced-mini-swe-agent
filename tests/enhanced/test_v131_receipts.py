"""Offline receipt checks with synthetic SQLite rows, without constructing any model or live ledger."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v131.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, TURN_BUDGET
from experiments.v131.receipts import audit

IDS = ["alpha", "beta", "gamma"]
ROWS = [
    ("alpha", "diagnose", 120000, 3000),
    ("beta", "diagnose", 160000, None),
    ("gamma", "diagnose", 91000, 0),
    ("alpha", "repair", 122000, 15000),
    ("alpha", "repair", 140000, 24000),
]
Ticket = tuple[str, str, int, int | None]


def log(root: Path, case: str, phase: str) -> Path:
    return root / "runs/v131/dev-01" / phase / case / "usage.jsonl"


def ledger(root: Path) -> Path:
    return root / "runs/v131/total.sqlite"


def seed(root: Path, ids: list[str], rows: list[Ticket], approvals: list[tuple[str, int]]) -> None:
    ledger(root).parent.mkdir(parents=True)
    with closing(sqlite3.connect(ledger(root))) as db, db:
        db.execute("CREATE TABLE plan (id INTEGER PRIMARY KEY, ids TEXT)")
        db.execute("CREATE TABLE approved (instance TEXT, diagnostic_id INTEGER)")
        db.execute(
            "CREATE TABLE requests (id INTEGER PRIMARY KEY,instance TEXT,phase TEXT,reserved INTEGER,cost INTEGER)"
        )
        db.execute("INSERT INTO plan VALUES (0,?)", (json.dumps(ids),))
        db.executemany("INSERT INTO approved VALUES (?,?)", approvals)
        db.execute("INSERT INTO requests VALUES (0,'previous','import',?,?)", (PRIOR, PRIOR))
        db.executemany("INSERT INTO requests VALUES (?,?,?,?,?)", [(n, *row) for n, row in enumerate(rows, 1)])
    sums, counts = {}, {}
    for case, phase, reserved, paid in rows:
        key = (case, phase)
        amount = reserved if paid is None else paid
        sums[key] = sums.get(key, 0) + amount
        counts[key] = counts.get(key, 0) + 1
        record = {
            "call": counts[key],
            "phase": phase,
            "reserved_usd": reserved / UNITS_PER_USD,
            "cost_usd": amount / UNITS_PER_USD,
            "cumulative_usd": sums[key] / UNITS_PER_USD,
        }
        if paid is None:
            record.update(status="APIConnectionError")
        else:
            record.update(status="ok", input_tokens=paid // 3, output_tokens=0, finish_reason="stop")
        path = log(root, case, phase)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as f:
            f.write(json.dumps(record).encode() + b"\n")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    seed(tmp_path, IDS, ROWS, [("alpha", 1), ("gamma", 3)])
    empty = log(tmp_path, "gamma", "repair")
    empty.parent.mkdir(parents=True)
    empty.touch()
    return tmp_path


def test_phase_totals_reset_but_case_cost_continues_and_pending_is_charged(root: Path):
    original = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = audit(root, IDS)
    assert result["project_units"] == PRIOR + 202000 and result["pending"] == 1
    assert result["calls"] == 5 and result["cost_units"] == 202000
    a, b, c = (result["by_case"][i] for i in IDS)
    assert a["cost_units"] == 42000 and a["calls"] == 3 and a["phases"]["repair"]["cost_units"] == 39000
    assert b["cost_units"] == 160000 and not b["approved"] and b["pending"] == 1
    assert c["calls"] == 1 and c["approved"] and not c["phases"]["repair"]["calls"]
    assert json.loads(json.dumps(result)) == result == audit(root, IDS)
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == original


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("UPDATE requests SET reserved=1 WHERE id=0", "opening"),
        ("UPDATE requests SET reserved=10 WHERE id=1", "reservation"),
        ("UPDATE requests SET cost=-2 WHERE id=1", "charge"),
        ("UPDATE requests SET phase='extra' WHERE id=4", "phase"),
        ("UPDATE requests SET instance='other' WHERE id=1", "case"),
        ("DELETE FROM requests WHERE id=2", "ID"),
        ("DELETE FROM approved WHERE instance='alpha'", "approval"),
        ("UPDATE approved SET diagnostic_id=2 WHERE instance='alpha'", "approval"),
        ("INSERT INTO approved VALUES ('beta',2)", "Approval"),
        ("INSERT INTO approved VALUES ('other',2)", "approval"),
        ("INSERT INTO approved VALUES ('gamma',3)", "approval"),
        ("INSERT INTO requests VALUES (6,'alpha','diagnose',1,0)", "call limit"),
        ("INSERT INTO requests VALUES (6,'beta','repair',1,0)", "pending"),
    ],
)
def test_refuse_unaccounted_or_misordered_requests(root: Path, sql: str, reason: str):
    with closing(sqlite3.connect(ledger(root))) as db, db:
        db.execute(sql)
    with pytest.raises(ValueError, match=reason):
        audit(root, IDS)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("call", True),
        ("phase", "repair"),
        ("reserved_usd", 0.03 + 1e-12),
        ("cost_usd", 1),
        ("cumulative_usd", 0),
        ("input_tokens", 1001),
        ("output_tokens", True),
        ("status", "missing_usage"),
    ],
)
def test_reject_tampered_charge_or_receipt_metadata(root: Path, field: str, value: object):
    path = log(root, "alpha", "diagnose")
    rec = json.loads(path.read_bytes())
    path.write_bytes(json.dumps(rec | {field: value}).encode() + b"\n")
    with pytest.raises(ValueError, match="Receipt|settlement"):
        audit(root, IDS)


def test_failed_receipts_and_extra_or_missing_files(root: Path):
    path = log(root, "beta", "diagnose")
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"APIConnectionError", b"ok"))
    with pytest.raises(ValueError, match="Unsettled"):
        audit(root, IDS)
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="Missing"):
        audit(root, IDS)
    path.write_bytes(raw + raw)
    with pytest.raises(ValueError, match="Unregistered receipt"):
        audit(root, IDS)
    path.write_bytes(raw)
    orphan = log(root, "other", "repair")
    orphan.parent.mkdir()
    orphan.write_bytes(raw)
    with pytest.raises(ValueError, match="Unregistered usage"):
        audit(root, IDS)


def test_prior_plan_case_order_and_single_diagnosis(tmp_path: Path):
    seed(tmp_path, IDS, ROWS[:2], [])
    with pytest.raises(ValueError, match="one diagnosis"):
        audit(tmp_path, IDS)
    with pytest.raises(ValueError, match="plan"):
        audit(tmp_path, list(reversed(IDS)))
    for bad in (["alpha", "alpha"], [], ["../alpha"]):
        with pytest.raises(ValueError, match="distinct"):
            audit(tmp_path, bad)


@pytest.mark.parametrize(
    ("first", "repair", "count", "reason"),
    [
        (3000, CASE_CAP - 2999, 1, "reservation"),
        (TURN_BUDGET + 1, 500, 1, "turn budget"),
        (0, 3000, CALLS["repair"] + 1, "call limit"),
    ],
)
def test_combined_case_and_phase_limits(tmp_path: Path, first: int, repair: int, count: int, reason: str):
    seed(tmp_path, ["a"], [("a", "diagnose", CASE_CAP, first)] + [("a", "repair", repair, 3)] * count, [("a", 1)])
    with pytest.raises(ValueError, match=reason):
        audit(tmp_path, ["a"])


def test_replay_checks_each_reservation_even_if_final_settlement_fits(tmp_path: Path):
    ids = ["a", "b", "c", "d"]
    rows = [(i, "diagnose", BATCH_CAP // 4, None) for i in ids[:3]]
    seed(tmp_path, ids, rows + [("d", "diagnose", BATCH_CAP // 4 + 1, 3)], [])
    with pytest.raises(ValueError, match="reservation"):
        audit(tmp_path, ids)


def test_exact_hard_limit_and_unknown_terminal_repair(tmp_path: Path):
    seed(tmp_path, ["a"], [("a", "diagnose", 90000, 3000), ("a", "repair", CASE_CAP - 3000, None)], [("a", 1)])
    result = audit(tmp_path, ["a"])
    assert result["project_units"] == PRIOR + CASE_CAP and result["pending"] == 1
