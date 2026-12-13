"""Persistent spending cap shared by all V7 workers. Outstanding reservations count in full."""

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

UNITS_PER_USD = 4_000_000
MAX_UNITS = 10 * UNITS_PER_USD
# Midnight in Shanghai at the end of the authorized day.
DEADLINE = datetime(2026, 12, 13, 16, tzinfo=timezone.utc).timestamp()


class BudgetExhausted(RuntimeError):
    pass


def _pilot_units(directory: Path) -> int:
    total = Decimal(0)
    for log in directory.glob("pair-0[12]/*/usage.jsonl"):
        for line in log.read_text(encoding="utf-8").splitlines():
            cost = Decimal(json.loads(line, parse_float=Decimal)["cost_usd"])
            if not cost.is_finite() or cost < 0:
                raise ValueError("Invalid pilot charge")
            total += cost
    return int((total * UNITS_PER_USD).to_integral_value(rounding=ROUND_CEILING))


def _spent(db: sqlite3.Connection) -> int:
    return db.execute("SELECT SUM(COALESCE(cost, reserved)) FROM requests").fetchone()[0]


class Ledger:
    def __init__(self, root: Path, *, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.path = root / "runs" / "v7" / "total.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, "
                "reserved INTEGER NOT NULL, cost INTEGER)"
            )
            if not db.execute("SELECT 1 FROM requests WHERE id=0").fetchone():
                units = _pilot_units(self.path.parent)
                db.execute("INSERT INTO requests VALUES (0, 'pilot', 'import', ?, ?)", (units, units))

    def reserve(self, case: str, phase: str, units: int) -> int:
        if type(units) is not int or units <= 0:
            raise ValueError("Reservation must be a positive integer")
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self.clock() >= DEADLINE:
                raise BudgetExhausted("The authorized day has ended")
            if _spent(db) + units > MAX_UNITS:
                raise BudgetExhausted("Request would exceed the shared $10 limit")
            return db.execute(
                "INSERT INTO requests (instance, phase, reserved) VALUES (?, ?, ?)", (case, phase, units)
            ).lastrowid

    def settle(self, request_id: int, units: int) -> None:
        if type(units) is not int or units < 0:
            raise ValueError("Charge must be a nonnegative integer")
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            updated = db.execute(
                "UPDATE requests SET cost=? WHERE id=? AND cost IS NULL AND reserved>=?", (units, request_id, units)
            )
            if updated.rowcount != 1:
                raise ValueError("Unknown or settled request, or charge exceeds reservation")

    def spent(self) -> float:
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            return _spent(db) / UNITS_PER_USD
