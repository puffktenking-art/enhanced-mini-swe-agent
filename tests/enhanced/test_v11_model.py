"""Offline synthetic SQLite accounts and typed response documents only."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from openai.types.chat import ChatCompletion

from experiments.v7.ledger import DEADLINE, UNITS_PER_USD
from experiments.v10.model import reservation
from experiments.v11.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, SECONDS, ReviewLedger, parse_review, review_request
from minisweagent.exceptions import LimitsExceeded

SCHEMA = {
    "type": "object",
    "properties": {"keep": {"type": "boolean"}, "score": {"type": "number"}},
    "required": ["keep", "score"],
    "additionalProperties": False,
}


@pytest.fixture
def previous(tmp_path: Path) -> Path:
    path = tmp_path / "runs/v10/total.sqlite"
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE requests(reserved INTEGER NOT NULL, cost INTEGER)")
        db.executemany("INSERT INTO requests VALUES (?,?)", [(PRIOR, PRIOR - 900), (900, None)])
    return path


def test_concurrent_unsettled_reservations_persist_and_settle_once(tmp_path: Path, previous: Path):
    original = previous.read_bytes()
    ledger = ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE - 1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(ledger.reserve, "sample", "v11", CASE_CAP // 4) for _ in range(12)]
    ids = [job.result() for job in futures if job.exception() is None]
    failures = [job.exception() for job in futures if job.exception()]
    assert len(ids) == len(set(ids)) == 4 and len(failures) == 8
    assert all(isinstance(exc, LimitsExceeded) for exc in failures)
    assert all(exc.messages[-1]["extra"]["limit_reason"] == "case_reservation" for exc in failures)
    assert ledger.spent() == (PRIOR + CASE_CAP) / UNITS_PER_USD
    with pytest.raises(ValueError, match="reservation"):
        ledger.settle(ids[0], CASE_CAP // 4 + 1)
    ledger.settle(ids[0], 10)
    with pytest.raises(ValueError, match="settled"):
        ledger.settle(ids[0], 0)
    reopened = ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE - 1)
    assert reopened.spent() == (PRIOR + 3 * CASE_CAP // 4 + 10) / UNITS_PER_USD
    assert previous.read_bytes() == original and reopened.path == tmp_path / "runs/v11/total.sqlite"


def test_concurrent_batch_cap_includes_prior_and_outstanding_requests(tmp_path: Path, previous: Path):
    names = {f"synthetic-{i}" for i in range(25)}
    ledger = ReviewLedger(tmp_path, allowed=names, clock=lambda: DEADLINE - 1)
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [pool.submit(ledger.reserve, name, "v11", CASE_CAP) for name in names]
    blocked = [job.exception() for job in jobs if job.exception()]
    assert len(blocked) == 2 and all(isinstance(exc, LimitsExceeded) for exc in blocked)
    assert all(exc.messages[-1]["extra"]["limit_reason"] == "project_reservation" for exc in blocked)
    assert PRIOR == 24_332_460 and CASE_CAP == 600_000
    assert ledger.spent() == BATCH_CAP / UNITS_PER_USD == 9.533115


def test_prior_rechecked_on_each_call_and_opening_row_cannot_disappear(tmp_path: Path, previous: Path):
    ledger = ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE - 1)
    ledger.reserve("sample", "v11", 20)
    with closing(sqlite3.connect(previous)) as db, db:
        db.execute("UPDATE requests SET cost=100 WHERE cost IS NULL")
    with pytest.raises(ValueError, match="V10 balance"):
        ledger.reserve("sample", "v11", 1)
    assert ledger.spent() == (PRIOR + 20) / UNITS_PER_USD
    with closing(sqlite3.connect(previous)) as db, db:
        db.execute("UPDATE requests SET cost=NULL WHERE cost=100")
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute("UPDATE requests SET cost=0 WHERE id=0")
    with pytest.raises(ValueError, match="opening balance"):
        ledger.reserve("sample", "v11", 1)
    with pytest.raises(ValueError, match="opening balance"):
        ReviewLedger(tmp_path, allowed={"sample"})


def test_missing_previous_database_is_not_created(tmp_path: Path):
    with pytest.raises(sqlite3.OperationalError):
        ReviewLedger(tmp_path, allowed={"sample"})
    assert not (tmp_path / "runs/v10/total.sqlite").exists()
    assert not (tmp_path / "runs/v11/total.sqlite").exists()


def test_allowlist_phase_deadline_and_call_count_survive_reopening(tmp_path: Path, previous: Path):
    ledger = ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE - 1)
    for args in [("other", "v11", 1), ("sample", "draft", 1), ("sample", "v11", True), ("sample", "v11", 0)]:
        with pytest.raises(ValueError, match="reservation"):
            ledger.reserve(*args)
    assert ledger.spent() == 6.083115 and CALLS == 18 and SECONDS == 360
    for _ in range(CALLS):
        ledger.settle(ledger.reserve("sample", "v11", 1), 0)
    with pytest.raises(LimitsExceeded) as blocked:
        ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE - 1).reserve("sample", "v11", 1)
    assert blocked.value.messages[-1]["extra"]["limit_reason"] == "calls"
    with pytest.raises(LimitsExceeded) as expired:
        ReviewLedger(tmp_path, allowed={"sample"}, clock=lambda: DEADLINE).reserve("sample", "v11", 1)
    assert expired.value.messages[-1]["extra"] == {
        "exit_status": "TimeExceeded",
        "limit_reason": "deadline",
        "submission": "",
    }
    assert ledger.spent() == PRIOR / UNITS_PER_USD


def document(text: str, finish: str = "stop", refusal: str | None = None) -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "synthetic",
            "created": 0,
            "model": "gpt-5.4-mini",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": text, "refusal": refusal},
                }
            ],
        }
    )


def test_structured_review_is_one_strict_request_without_tools():
    request = review_request("synthetic review", SCHEMA)
    assert request["model"] == "gpt-5.4-mini" and request["max_completion_tokens"] == 2048
    assert request["store"] is False and "tools" not in request
    assert request["messages"] == [{"role": "user", "content": "synthetic review"}]
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "review", "schema": SCHEMA, "strict": True},
    }
    assert 0 < reservation(request) < CASE_CAP
    assert parse_review(document('{"keep": true, "score": 0.7}'), SCHEMA) == {"keep": True, "score": 0.7}
    with pytest.raises(ValueError, match="object schema"):
        review_request("invalid", {"type": "array"})


@pytest.mark.parametrize(
    ("text", "finish", "refusal"),
    [
        ('{"keep":true,"score":1}', "length", None),
        ('{"keep":true,"score":1}', "stop", "refused"),
        ('{"keep":true,"score":NaN}', "stop", None),
        ('{"keep":true,"score":1e999}', "stop", None),
        ('{"keep":false,"keep":true,"score":1}', "stop", None),
        ('{"keep":true,"score":1,"extra":3}', "stop", None),
        ('{"keep":"true","score":1}', "stop", None),
        ('{"keep":true}', "stop", None),
        ("[]", "stop", None),
        ("{", "stop", None),
    ],
)
def test_invalid_or_truncated_review_is_never_accepted(text: str, finish: str, refusal: str | None):
    with pytest.raises(ValueError):
        parse_review(document(text, finish, refusal), SCHEMA)
