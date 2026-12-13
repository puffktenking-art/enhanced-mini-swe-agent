"""Cap each dev case and the whole project before a request leaves the process."""

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from openai.types.chat import ChatCompletion

from experiments.v7.ledger import DEADLINE, MAX_UNITS, Ledger
from experiments.v7.model import MODEL, BudgetModel
from minisweagent.exceptions import LimitsExceeded
from minisweagent.models.litellm_model import LitellmModel

PRIOR = 19_850_079
CASE_CAP = 520_000
CALLS = 25
SECONDS = 360
BATCH_CAP = PRIOR + 23 * CASE_CAP


def reservation(request: dict) -> int:
    """Same quarter-microdollar upper bound used by BudgetModel before network I/O."""
    return (
        3 * (len(json.dumps(request).encode()) + 8192 + 128 * len(request["messages"]))
        + 18 * request["max_completion_tokens"]
    )


def fit_request(request: dict, remaining: int) -> dict:
    """Shrink old observations only if the unmodified request cannot be funded."""
    if reservation(request) <= remaining:
        return request
    messages = list(request["messages"])
    candidate = request | {"messages": messages}
    latest = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=0)
    for i, msg in enumerate(messages[:latest]):
        data = msg.get("content")
        if msg["role"] == "tool" and isinstance(data, str) and len(data) > 512:
            messages[i] = msg | {"content": data[:160] + "\n[earlier output shortened]\n" + data[-160:]}
            if reservation(candidate) <= remaining:
                return candidate
    return candidate


def stop(reason: str) -> None:
    status = "TimeExceeded" if reason == "deadline" else "LimitsExceeded"
    raise LimitsExceeded(
        {"role": "exit", "content": status, "extra": {"exit_status": status, "submission": "", "limit_reason": reason}}
    )


class DevLedger(Ledger):
    """Import the earlier numeric balance without loading any evaluation data."""

    def __init__(self, root: Path, *, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.previous = (root / "runs/holdout30-02/total.sqlite").resolve().as_uri() + "?mode=ro"
        self.path = root / "runs/v10/total.sqlite"
        self._check_balance()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, "
                "reserved INTEGER NOT NULL, cost INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO requests VALUES (0,'previous','import',?,?)", (PRIOR, PRIOR))
            if db.execute("SELECT cost,reserved FROM requests WHERE id=0").fetchone() != (PRIOR, PRIOR):
                raise ValueError("Wrong initial balance")

    def _check_balance(self) -> None:
        with closing(sqlite3.connect(self.previous, uri=True)) as prior:
            if prior.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone() != (PRIOR,):
                raise ValueError("Reconcile previous reservations before starting V10")

    def reserve(self, case: str, phase: str, units: int) -> int:
        if not case or phase != "v10" or type(units) is not int or units <= 0:
            raise ValueError("Invalid request")
        self._check_balance()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            calls, used = db.execute(
                "SELECT count(*),COALESCE(SUM(COALESCE(cost,reserved)),0) FROM requests WHERE instance=?", (case,)
            ).fetchone()
            total = db.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone()[0]
            if self.clock() >= DEADLINE:
                stop("deadline")
            if calls >= CALLS:
                stop("calls")
            if used + units > CASE_CAP:
                stop("case_reservation")
            if total + units > min(BATCH_CAP, MAX_UNITS):
                stop("project_reservation")
            return db.execute(
                "INSERT INTO requests(instance,phase,reserved) VALUES (?,?,?)", (case, phase, units)
            ).lastrowid


class DevModel(BudgetModel):
    def __init__(self, out: Path, config: dict, ledger: DevLedger):
        LitellmModel.__init__(self, **(config | {"model_name": f"openai/{MODEL}", "model_kwargs": {}}))
        self.case = out.name
        self.budget = ledger
        self.call_limit = CALLS
        self.ledger = out / "usage.jsonl"
        self.ledger.touch(exist_ok=False)
        self.deadline = time.monotonic() + SECONDS
        self.phase = "v10"
        self.calls = self._units = self.compactions = 0
        self._last_cost = 0.0

    def _complete(self, request: dict) -> ChatCompletion:
        remaining = CASE_CAP - self._units
        fitted = fit_request(request, remaining)
        if reservation(fitted) > remaining:
            stop("case_reservation")
        self.compactions += int(fitted != request)
        return super()._complete(fitted)
