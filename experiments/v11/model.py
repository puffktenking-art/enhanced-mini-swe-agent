"""Budget for V11 development runs. Agent and structured review share one ledger."""

import json
import sqlite3
import time
from collections.abc import Callable, Collection
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator
from openai.types.chat import ChatCompletion
from referencing import Registry

from experiments.v7.ledger import DEADLINE, MAX_UNITS, Ledger
from experiments.v7.model import MODEL, OUTPUT_LIMIT, BudgetModel
from experiments.v10.model import fit_request, reservation, stop
from experiments.v10.sandbox import cases
from minisweagent.models.litellm_model import LitellmModel

PRIOR = 24_332_460
CASE_CAP = 600_000
CALLS = 18
SECONDS = 360
BATCH_CAP = PRIOR + 23 * CASE_CAP


class ReviewLedger(Ledger):
    def __init__(self, root: Path, *, clock: Callable[[], float] = time.time, allowed: Collection[str] | None = None):
        self.clock = clock
        self.allowed = frozenset(allowed if allowed is not None else (r["instance_id"] for r in cases(root)))
        self.previous = (root / "runs/v10/total.sqlite").resolve().as_uri() + "?mode=ro"
        self.path = root / "runs/v11/total.sqlite"
        self._check_balance()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, "
                "reserved INTEGER NOT NULL, cost INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO requests VALUES (0,'previous','import',?,?)", (PRIOR, PRIOR))
            self._check_import(db)

    def _check_balance(self) -> None:
        with closing(sqlite3.connect(self.previous, uri=True, timeout=30)) as prior:
            if prior.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone() != (PRIOR,):
                raise ValueError("V10 balance changed. Reconcile reservations before continuing")

    @staticmethod
    def _check_import(db: sqlite3.Connection) -> None:
        if db.execute("SELECT instance,phase,reserved,cost FROM requests WHERE id=0").fetchone() != (
            "previous",
            "import",
            PRIOR,
            PRIOR,
        ):
            raise ValueError("V11 opening balance changed")

    def reserve(self, case: str, phase: str, units: int) -> int:
        if not case or case not in self.allowed or phase != "v11" or type(units) is not int or units <= 0:
            raise ValueError("Invalid V11 development reservation")
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._check_balance()
            self._check_import(db)
            calls, used = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(COALESCE(cost,reserved)),0) FROM requests WHERE instance=?", (case,)
            ).fetchone()
            total = db.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone()[0]
            if self.clock() >= DEADLINE:
                stop("deadline")
            if calls >= CALLS:
                stop("calls")
            if used + units > CASE_CAP:
                stop("case_reservation")
            if total + units > min(MAX_UNITS, BATCH_CAP):
                stop("project_reservation")
            return db.execute(
                "INSERT INTO requests(instance,phase,reserved) VALUES (?,?,?)", (case, phase, units)
            ).lastrowid


def review_request(prompt: str, schema: dict) -> dict:
    if schema.get("type") != "object":
        raise ValueError("Expected an object schema")
    Draft202012Validator.check_schema(schema)
    return {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "review", "strict": True, "schema": schema},
        },
        "max_completion_tokens": OUTPUT_LIMIT,
        "store": False,
    }


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def parse_review(response: ChatCompletion, schema: dict) -> dict:
    (choice,) = response.choices
    message = choice.message
    if choice.finish_reason != "stop" or message.refusal or message.tool_calls or not message.content:
        raise ValueError("Incomplete or refused structured review")
    data = json.loads(message.content, object_pairs_hook=_unique_object)
    json.dumps(data, allow_nan=False)
    if not isinstance(data, dict) or not Draft202012Validator(schema, registry=Registry()).is_valid(data):
        raise ValueError("Review does not match the requested schema")
    return data


class ReviewModel(BudgetModel):
    def __init__(self, out: Path, config: dict, ledger: ReviewLedger):
        if out.name not in ledger.allowed:
            raise ValueError("Unknown development instance")
        LitellmModel.__init__(self, **(config | {"model_name": f"openai/{MODEL}", "model_kwargs": {}}))
        self.case = out.name
        self.budget = ledger
        self.call_limit = CALLS
        self.ledger = out / "usage.jsonl"
        self.ledger.touch(exist_ok=False)
        self.deadline = time.monotonic() + SECONDS
        self.phase = "v11"
        self.calls = self._units = self.compactions = 0
        self._last_cost = 0.0

    def _complete(self, request: dict) -> ChatCompletion:
        remaining = CASE_CAP - self._units
        fitted = fit_request(request, remaining)
        if reservation(fitted) > remaining:
            stop("case_reservation")
        self.compactions += int(fitted != request)
        return super()._complete(fitted)

    def complete_json(self, prompt: str, schema: dict) -> dict:
        return parse_review(self._complete(review_request(prompt, schema)), schema)
