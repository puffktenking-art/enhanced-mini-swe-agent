"""One shared ledger for the two predeclared V13 development arms."""

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from openai.types.chat import ChatCompletion

from experiments.v7.ledger import DEADLINE, MAX_UNITS, _spent
from experiments.v10.model import CALLS, CASE_CAP, DevLedger, DevModel, stop

PRIOR = 37_233_018
ARMS = ("control", "member-a")
ARM_CAP = 1_376_000
TURN_BUDGET = 196_000


class Ledger13(DevLedger):
    def __init__(self, root: Path, ids: list[str], *, clock: Callable[[], float] = time.time):
        if not ids or any(not isinstance(i, str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Expected distinct development IDs")
        self.clock = clock
        self.ids = tuple(ids)
        self.previous = (root / "runs/holdout30-03/total.sqlite").resolve().as_uri() + "?mode=ro"
        self.path = root / "runs/v13/total.sqlite"
        self._check_balance()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS plan (id INTEGER PRIMARY KEY, ids TEXT NOT NULL)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT NOT NULL, "
                "phase TEXT NOT NULL, reserved INTEGER NOT NULL CHECK(reserved > 0), "
                "cost INTEGER CHECK(cost BETWEEN 0 AND reserved))"
            )
            if not db.execute("SELECT 1 FROM plan").fetchone() and not db.execute("SELECT 1 FROM requests").fetchone():
                db.execute("INSERT INTO plan VALUES (0, ?)", (json.dumps(self.ids),))
                db.execute("INSERT INTO requests VALUES (0, 'previous', 'import', ?, ?)", (PRIOR, PRIOR))
            self._verify(db)

    def _check_balance(self) -> None:
        with closing(sqlite3.connect(self.previous, uri=True, timeout=30)) as db:
            if db.execute("SELECT sum(coalesce(cost,reserved)),sum(cost IS NULL) FROM requests").fetchone() != (
                PRIOR,
                0,
            ):
                raise ValueError("Changed or unsettled previous balance")

    def _verify(self, db: sqlite3.Connection) -> None:
        if db.execute("SELECT id,ids FROM plan").fetchall() != [(0, json.dumps(self.ids))]:
            raise ValueError("Changed development plan")
        if db.execute("SELECT * FROM requests WHERE id=0").fetchone() != (0, "previous", "import", PRIOR, PRIOR):
            raise ValueError("Changed initial balance")

    def validate(self, case: str, phase: str) -> None:
        if phase not in ARMS or case not in self.ids:
            raise ValueError("Unregistered arm or development case")

    def reserve(self, case: str, phase: str, units: int) -> int:
        self.validate(case, phase)
        if type(units) is not int or units <= 0:
            raise ValueError("Reservation must be a positive integer")
        self._check_balance()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._verify(db)
            calls, used, pending = db.execute(
                "SELECT count(*),coalesce(sum(coalesce(cost,reserved)),0),sum(cost IS NULL) "
                "FROM requests WHERE instance=? AND phase=?",
                (case, phase),
            ).fetchone()
            arm_used = db.execute(
                "SELECT coalesce(sum(coalesce(cost,reserved)),0) FROM requests WHERE phase=?", (phase,)
            ).fetchone()[0]
            if self.clock() >= DEADLINE:
                stop("deadline")
            if calls >= CALLS:
                stop("calls")
            if used >= TURN_BUDGET:
                stop("turn_budget")
            if used + units > CASE_CAP:
                stop("case_reservation")
            if pending:
                stop("unsettled")
            if arm_used + units > ARM_CAP:
                stop("arm_reservation")
            if _spent(db) + units > MAX_UNITS:
                stop("project_reservation")
            return db.execute(
                "INSERT INTO requests(instance,phase,reserved) VALUES (?,?,?)", (case, phase, units)
            ).lastrowid


class Model13(DevModel):
    """Inherit V10 compaction, single-attempt requests and receipt settlement."""

    def __init__(self, out: Path, config: dict, ledger: Ledger13, arm: str):
        ledger.validate(out.name, arm)
        super().__init__(out, config, ledger)
        self.phase = arm

    def _complete(self, request: dict) -> ChatCompletion:
        if self._units >= TURN_BUDGET:
            stop("turn_budget")
        return super()._complete(request)
