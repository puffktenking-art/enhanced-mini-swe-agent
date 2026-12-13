"""Budget for one public DEV diagnosis and a bounded follow-up on a reproduced failure."""

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from openai.types.chat import ChatCompletion

from experiments.v7.ledger import DEADLINE, MAX_UNITS, _spent
from experiments.v10.model import DevLedger, DevModel, fit_request, reservation, stop

PRIOR = 38_889_894
BATCH_CAP = 1_040_000
CASE_CAP = 300_000
TURN_BUDGET = 164_000
CALLS = {"diagnose": 1, "repair": 8}


class Ledger131(DevLedger):
    def __init__(self, root: Path, ids: list[str], *, clock: Callable[[], float] = time.time):
        if not ids or any(not isinstance(i, str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Expected distinct development IDs")
        self.ids = tuple(ids)
        self.clock = clock
        self.path = root / "runs/v131/total.sqlite"
        self.previous = (root / "runs/v13/total.sqlite").resolve().as_uri() + "?mode=ro"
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
            db.execute(
                "CREATE TABLE IF NOT EXISTS approved (instance TEXT PRIMARY KEY, diagnostic_id INTEGER UNIQUE NOT NULL)"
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
        if phase not in CALLS or case not in self.ids:
            raise ValueError("Unregistered phase or development case")

    def allow_repair(self, case: str) -> None:
        """Called by the controller only after confirming a failure with public evidence."""
        self.validate(case, "repair")
        self._check_balance()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._verify(db)
            diagnoses = db.execute(
                "SELECT id,cost FROM requests WHERE instance=? AND phase='diagnose'", (case,)
            ).fetchall()
            if len(diagnoses) != 1 or diagnoses[0][1] is None:
                raise ValueError("Expected one settled diagnosis")
            db.execute("INSERT OR IGNORE INTO approved VALUES (?,?)", (case, diagnoses[0][0]))

    def case_units(self, case: str) -> int:
        self.validate(case, "diagnose")
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            return db.execute(
                "SELECT coalesce(sum(coalesce(cost,reserved)),0) FROM requests WHERE instance=? AND id>0", (case,)
            ).fetchone()[0]

    def _remaining(self, db: sqlite3.Connection, case: str, phase: str) -> tuple[int, str]:
        self._verify(db)
        if self.clock() >= DEADLINE:
            stop("deadline")
        calls, used, pending = db.execute(
            "SELECT count(CASE WHEN phase=? THEN 1 END),coalesce(sum(coalesce(cost,reserved)),0),sum(cost IS NULL) "
            "FROM requests WHERE instance=? AND id>0",
            (phase, case),
        ).fetchone()
        if pending:
            stop("unsettled")
        if calls >= CALLS[phase]:
            stop("calls")
        if (
            phase == "repair"
            and not db.execute(
                "SELECT 1 FROM approved a JOIN requests r ON a.diagnostic_id=r.id AND a.instance=r.instance "
                "WHERE a.instance=? AND r.phase='diagnose' AND r.cost IS NOT NULL",
                (case,),
            ).fetchone()
        ):
            stop("diagnostic_required")
        if used >= TURN_BUDGET:
            stop("turn_budget")
        batch_left = min(MAX_UNITS, PRIOR + BATCH_CAP) - _spent(db)
        if batch_left < CASE_CAP - used:
            return batch_left, "project_reservation"
        return CASE_CAP - used, "case_reservation"

    def remaining(self, case: str, phase: str) -> tuple[int, str]:
        self.validate(case, phase)
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            return self._remaining(db, case, phase)

    def reserve(self, case: str, phase: str, units: int) -> int:
        self.validate(case, phase)
        if type(units) is not int or units <= 0:
            raise ValueError("Reservation must be a positive integer")
        self._check_balance()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            available, reason = self._remaining(db, case, phase)
            if units > available:
                stop(reason)
            return db.execute(
                "INSERT INTO requests(instance,phase,reserved) VALUES (?,?,?)", (case, phase, units)
            ).lastrowid


class Model131(DevModel):
    def __init__(self, out: Path, config: dict, ledger: Ledger131, phase: str):
        ledger.validate(out.name, phase)
        super().__init__(out, config, ledger)
        self.phase = phase
        self.call_limit = CALLS[phase]

    def _complete(self, request: dict) -> ChatCompletion:
        available, reason = self.budget.remaining(self.case, self.phase)
        fitted = fit_request(request, available)
        if reservation(fitted) > available:
            stop(reason)
        self.compactions += int(fitted != request)
        return super()._complete(fitted)
