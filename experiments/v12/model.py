"""Single-attempt V12 requests with one persistent cap per development case."""

import sqlite3
import time
from collections.abc import Callable, Collection
from contextlib import closing
from pathlib import Path

from openai.types.chat import ChatCompletion

from experiments.v7.ledger import DEADLINE, MAX_UNITS, _spent
from experiments.v7.model import BudgetModel
from experiments.v10.model import fit_request, reservation, stop
from experiments.v10.sandbox import cases
from experiments.v11.model import ReviewLedger, ReviewModel

PRIOR = 25_901_571
CASE_CAP = 560_000
BATCH_CAP = PRIOR + 23 * CASE_CAP
CALLS = 20
SECONDS = 360


def _require_room(units: int, case_left: int, project_left: int) -> None:
    if units > case_left:
        stop("case_reservation")
    if units > project_left:
        stop("project_reservation")


class WitnessLedger(ReviewLedger):
    """Carry forward only a fully settled V11 balance. Pending V12 calls count in full."""

    def __init__(self, root: Path, *, clock: Callable[[], float] = time.time, allowed: Collection[str] | None = None):
        self.clock = clock
        self.allowed = frozenset(allowed if allowed is not None else (row["instance_id"] for row in cases(root)))
        self.previous = (root / "runs/v11/total.sqlite").resolve().as_uri() + "?mode=ro"
        self.path = root / "runs/v12/total.sqlite"
        self._check_balance()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, "
                "reserved INTEGER NOT NULL, cost INTEGER)"
            )
            if not db.execute("SELECT 1 FROM requests LIMIT 1").fetchone():
                db.execute("INSERT INTO requests VALUES (0,'previous','import',?,?)", (PRIOR, PRIOR))
            self._check_import(db)

    def _check_balance(self) -> None:
        with closing(sqlite3.connect(self.previous, uri=True, timeout=30)) as prior:
            state = prior.execute("SELECT SUM(cost), COUNT(*) - COUNT(cost) FROM requests").fetchone()
            if state != (PRIOR, 0):
                raise ValueError("Expected the fully settled V11 balance")

    @staticmethod
    def _check_import(db: sqlite3.Connection) -> None:
        opening = db.execute("SELECT instance,phase,reserved,cost FROM requests WHERE id=0").fetchone()
        if opening != ("previous", "import", PRIOR, PRIOR):
            raise ValueError("V12 opening balance changed")

    def _room(self, db: sqlite3.Connection, case: str) -> tuple[int, int]:
        if not case or case not in self.allowed:
            raise ValueError("Invalid V12 development reservation")
        self._check_balance()
        self._check_import(db)
        if self.clock() >= DEADLINE:
            stop("deadline")
        calls, used = db.execute(
            "SELECT COUNT(*),COALESCE(SUM(COALESCE(cost,reserved)),0) FROM requests WHERE instance=? AND id<>0", (case,)
        ).fetchone()
        if calls >= CALLS:
            stop("calls")
        return CASE_CAP - used, min(BATCH_CAP, MAX_UNITS) - _spent(db)

    def fit(self, case: str, request: dict) -> dict:
        """Size the request against all stages. The atomic reservation checks again."""
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            room = self._room(db, case)
        fitted = fit_request(request, min(room))
        _require_room(reservation(fitted), *room)
        return fitted

    def reserve(self, case: str, phase: str, units: int) -> int:
        if phase != "v12" or type(units) is not int or units <= 0:
            raise ValueError("Invalid V12 development reservation")
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _require_room(units, *self._room(db, case))
            return db.execute(
                "INSERT INTO requests(instance,phase,reserved) VALUES (?,?,?)", (case, phase, units)
            ).lastrowid


class WitnessModel(ReviewModel):
    """Share the agent and structured-check transport while keeping usage local to this instance."""

    def __init__(self, out: Path, config: dict, ledger: WitnessLedger):
        super().__init__(out, config, ledger)
        self.phase = "v12"
        self.call_limit = CALLS
        self.deadline = time.monotonic() + SECONDS

    def _complete(self, request: dict) -> ChatCompletion:
        fitted = self.budget.fit(self.case, request)
        self.compactions += int(fitted != request)
        # V11's fitting method uses a different cap and only the current instance.
        return BudgetModel._complete(self, fitted)
