"""Read-only reconciliation of the two-stage V13.1 budget and its per-call receipts."""

import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from experiments.v7.ledger import MAX_UNITS, UNITS_PER_USD
from experiments.v7.model import OUTPUT_LIMIT
from experiments.v131.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, TURN_BUDGET


def _unique(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate receipt field")
    return data


def _usd(value: object, units: int) -> bool:
    return type(value) in (int, Decimal) and value == Decimal(units) / UNITS_PER_USD


def _receipt(line: bytes, phase: str, n: int, reserved: int, paid: int | None, cumulative: int) -> None:
    record = json.loads(line, parse_float=Decimal, object_pairs_hook=_unique)
    if (
        not isinstance(record, dict)
        or type(record.get("call")) is not int
        or record["call"] != n
        or record.get("phase") != phase
        or not _usd(record.get("reserved_usd"), reserved)
        or not _usd(record.get("cost_usd"), reserved if paid is None else paid)
        or not _usd(record.get("cumulative_usd"), cumulative)
    ):
        raise ValueError("Receipt does not match the reservation, charge or phase total")
    status = record.get("status")
    if paid is None:
        if (
            not isinstance(status, str)
            or not status.strip()
            or status == "ok"
            or "input_tokens" in record
            or "output_tokens" in record
        ):
            raise ValueError("Unsettled request requires a failure or missing-usage receipt")
        return
    inp, out = record.get("input_tokens"), record.get("output_tokens")
    if (
        status != "ok"
        or type(inp) is not int
        or type(out) is not int
        or inp < 0
        or not 0 <= out <= OUTPUT_LIMIT
        or 3 * inp + 18 * out != paid
    ):
        raise ValueError("Unexpected token charge or settlement status")


def _load(folder: Path, ids: list[str]) -> dict[tuple[str, str], bytes]:
    expected = {(case, phase): folder / phase / case / "usage.jsonl" for case in ids for phase in CALLS}
    if set(folder.rglob("usage.jsonl")) - set(expected.values()):
        raise ValueError("Unregistered usage log")
    data = {}
    for key, path in expected.items():
        if path.resolve() != path.absolute() or path.is_symlink():
            raise ValueError("Expected local receipts")
        data[key] = path.read_bytes() if path.is_file() else b""
    return data


def audit(root: Path, ids: list[str]) -> dict:
    """Check the reservation sequence using final settlements and full unresolved charges."""
    if (
        not ids
        or any(not isinstance(i, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", i) for i in ids)
        or len({i.casefold() for i in ids}) != len(ids)
    ):
        raise ValueError("Expected distinct local case IDs")
    folder = root / "runs/v131"
    ledger = folder / "total.sqlite"
    if not ledger.is_file() or ledger.resolve() != ledger.absolute():
        raise ValueError("Expected a local V13.1 ledger")
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT id,ids FROM plan").fetchall() != [(0, json.dumps(ids))]:
            raise ValueError("Ledger plan differs from the requested cohort")
        rows = db.execute("SELECT id,instance,phase,reserved,cost FROM requests ORDER BY id").fetchall()
        approved = db.execute("SELECT instance,diagnostic_id FROM approved ORDER BY instance").fetchall()
        logs = _load(folder / "dev-01", ids)
    if not rows or rows[0] != (0, "previous", "import", PRIOR, PRIOR):
        raise ValueError("Incorrect opening balance")
    allowed = dict(approved)
    if len(allowed) != len(approved) or not allowed.keys() <= set(ids):
        raise ValueError("Unknown or duplicate approval")
    lines = {k: raw.splitlines() for k, raw in logs.items()}
    by_case = {
        case: {
            "calls": 0,
            "cost_units": 0,
            "pending": 0,
            "approved": case in allowed,
            "phases": {
                phase: {"calls": 0, "cost_units": 0, "sha256": sha256(logs[case, phase]).hexdigest()} for phase in CALLS
            },
        }
        for case in ids
    }
    project = PRIOR
    settled = {}
    for index, (ticket, case, phase, reserved, paid) in enumerate(rows[1:], 1):
        if ticket != index or case not in by_case or phase not in CALLS:
            raise ValueError("Unexpected request ID, case or phase")
        stats = by_case[case]
        group = stats["phases"][phase]
        if stats["pending"] or group["calls"] >= CALLS[phase] or stats["cost_units"] >= TURN_BUDGET:
            raise ValueError("Request after pending charge, call limit or turn budget")
        if phase == "repair" and (case not in settled or allowed.get(case) != settled[case]):
            raise ValueError("Missing approval for a settled diagnosis")
        if (
            type(reserved) is not int
            or reserved <= 0
            or (paid is not None and (type(paid) is not int or not 0 <= paid <= reserved))
            or stats["cost_units"] + reserved > CASE_CAP
            or project + reserved > min(MAX_UNITS, PRIOR + BATCH_CAP)
        ):
            raise ValueError("Invalid charge or excessive reservation")
        if phase == "diagnose" and paid is not None:
            settled[case] = ticket
        amount = reserved if paid is None else paid
        project += amount
        stats["pending"] += int(paid is None)
        for item in (stats, group):
            item["cost_units"] += amount
            item["calls"] += 1
        n = group["calls"]
        if n > len(lines[case, phase]):
            raise ValueError("Missing receipt")
        _receipt(lines[case, phase][n - 1], phase, n, reserved, paid, group["cost_units"])
    if any(type(ticket) is not int or settled.get(case) != ticket for case, ticket in approved):
        raise ValueError("Approval disagrees with settled diagnosis")
    for stats in by_case.values():
        if stats["phases"]["diagnose"]["calls"] != 1:
            raise ValueError("Expected exactly one diagnosis per case")
    if any(len(raw) != by_case[i]["phases"][p]["calls"] for (i, p), raw in lines.items()):
        raise ValueError("Unregistered receipt")
    return {
        "project_units": project,
        "cost_units": project - PRIOR,
        "pending": sum(v["pending"] for v in by_case.values()),
        "calls": len(rows) - 1,
        "by_case": by_case,
        "ledger_sha256": sha256(json.dumps([ids, rows, approved], separators=(",", ":")).encode()).hexdigest(),
    }
