"""Cumulative budget for post-V7 work. V7's database stays read-only."""

import json
import sqlite3
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from experiments.v7.ledger import MAX_UNITS, UNITS_PER_USD, Ledger

V7_UNITS = 6_276_279


def verify_previous(root: Path) -> int:
    v7 = root / "runs/v7"
    old = (v7 / "total.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(old, uri=True)) as db:
        total = db.execute("SELECT SUM(COALESCE(cost, reserved)) FROM requests").fetchone()[0]
    summary = json.loads((v7 / "audit-01.json").read_text(encoding="utf8"), parse_float=Decimal)
    if total != V7_UNITS or summary["cost_totals"]["cost_usd"] * UNITS_PER_USD != total:
        raise ValueError("The historical spend changed. Reconcile before further calls.")
    return total


class Cumulative(Ledger):
    """Use one ledger for all subsequent rounds. Import V7 exactly once."""

    def __init__(self, root: Path, *, clock=time.time):
        self.clock = clock
        original = verify_previous(root)
        self.path = root / "runs/v8/total.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, "
                "reserved INTEGER NOT NULL, cost INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO requests VALUES (0,'v7','import',?,?)", (original, original))
            if db.execute("SELECT cost FROM requests WHERE id=0").fetchone() != (original,):
                raise ValueError("Incorrect carryover")

    def available(self) -> int:
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            return MAX_UNITS - db.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone()[0]
