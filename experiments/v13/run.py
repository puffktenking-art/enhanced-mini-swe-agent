"""Lock one matched development comparison. Compare both first passes without sharing candidates."""

import json
import logging
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import typer

from experiments.v7.ledger import DEADLINE, MAX_UNITS, UNITS_PER_USD
from experiments.v7.model import MODEL
from experiments.v10.model import CALLS, CASE_CAP, SECONDS
from experiments.v10.sandbox import sandbox
from experiments.v13.cohort import CONFIG, REPO, ROOT, SETTINGS, WORK, agent, cohort, emit, read, sha, stamp
from experiments.v13.model import ARM_CAP, PRIOR, TURN_BUDGET, Ledger13, Model13
from experiments.v13.offline import proof
from minisweagent.enhanced.v101 import admit

BATCH = "dev-01"
OUT = WORK / BATCH
ARMS = ("member-a", "control")
app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def protocol() -> tuple[dict, list[dict]]:
    rows, evidence = cohort()
    ids = [r["instance_id"] for r in rows]
    offline = read(proof())
    if (
        len(ids) != 5
        or len(evidence) != 23
        or offline["model_calls"]
        or offline["split"] != "dev"
        or [r["instance_id"] for r in offline["cases"]] != ids
        or any(not (x["malformed_rejected"] and x["explicit_resubmission_identical"]) for x in offline["cases"])
        or offline["tool_chars"][1] >= offline["tool_chars"][0]
        or offline["code"] != sha(Path(__file__).with_name("offline.py").read_bytes())
    ):
        raise ValueError("Missing or inconsistent preflight results")
    files = [CONFIG, REPO / "experiments/v7/ledger.py", REPO / "experiments/v7/model.py"]
    for path in ("src/minisweagent", "experiments/v10", "experiments/v101", "experiments/v13"):
        files.extend((REPO / path).rglob("*.py"))
    policy = {
        "split": "dev",
        "ids": ids,
        "arms": list(ARMS),
        "model": MODEL,
        "protocol": "One fresh first pass per arm, same task, base, image, limits and source admission. No correction rounds.",
        "control": "CheckpointAgent, stock SWE-bench instructions and V10.1 source gate",
        "member-a": "BudgetAgent, bounded observation history, current budget notice and nonterminal preflight",
        "cohort": "Cutoff before final request and latest recorded checkpoint missing or later than cutoff",
        "cases": evidence,
        "offline": sha(proof().read_bytes()),
        "images": {r["instance_id"]: r["image"] for r in rows},
        "order": "Member A then control. Same listed order per group. First four in pairs, last one alone.",
        "units_per_dollar": UNITS_PER_USD,
        "prior": PRIOR,
        "arm_cap": ARM_CAP,
        "total_limit": MAX_UNITS,
        "turn_cutoff": TURN_BUDGET,
        "reservation_limit": CASE_CAP,
        "calls": CALLS,
        "seconds": SECONDS,
        "primary": "Official resolved per 5 after both arms are frozen. Count empty submissions in denominator.",
        "secondary": "Eligible submissions, prompt usage, timing, and prior-to-exit validation failures.",
        "code": {p.relative_to(REPO).as_posix(): sha(p.read_bytes()) for p in sorted(files)},
    }
    return policy, rows


def verify_plan() -> list[dict]:
    rules, rows = protocol()
    plan = read(OUT / "plan.json")
    plan.pop("locked")
    if rules != plan:
        raise ValueError("Changed development plan")
    return rows


@app.command()
def lock() -> None:
    """Prespecify exactly one paid attempt for each of the two arms."""
    plan, _ = protocol()
    if PRIOR + 2 * ARM_CAP > MAX_UNITS or time.time() >= DEADLINE or (WORK / "total.sqlite").exists():
        raise ValueError("Budget, clock or prior ledger conflict")
    OUT.mkdir(exist_ok=False)
    emit(OUT / "plan.json", plan | {"locked": stamp()})
    print("Locked", len(plan["ids"]), "dev tasks", sha((OUT / "plan.json").read_bytes()))


def write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as f:
        f.write(data)


def solve(row: dict, arm: str, ledger: Ledger13) -> dict:
    i = row["instance_id"]
    folder = OUT / arm / i
    started = time.monotonic()
    begin = stamp()
    with sandbox(row) as env:
        folder.mkdir(parents=True, exist_ok=False)
        model = Model13(folder, SETTINGS["model"], ledger, arm)
        solver = agent(arm, model, env)
        try:
            response = solver.run(task=row["problem_statement"])
        except RuntimeError:
            receipts = [json.loads(line) for line in model.ledger.read_bytes().splitlines()]
            if not receipts or receipts[-1]["status"] == "ok":
                raise
            response = {"exit_status": "ProviderError", "submission": ""}
    raw = response.get("submission", "") or ""
    raw = raw if raw.strip() else ""
    status = response["exit_status"]
    origin = "empty"
    if raw:
        if status == "Submitted":
            origin = "explicit"
        elif response.get("submission_origin") == "checkpoint" and sha(raw.encode()) == solver.checkpoints.get(
            "sha256"
        ):
            origin = "checkpoint"
        else:
            raise ValueError("Unattributed draft")
    write_new(folder / "draft.patch", raw.encode())
    mode, patch = "empty", ""
    if raw:
        with sandbox(row) as clean:
            mode, patch = admit(clean, raw, origin=origin, expected_head=row["base_commit"])
    write_new(folder / "candidate.patch", patch.encode())
    events = getattr(solver, "events", [])
    emit(folder / "events.json", {"events": events})
    record = {
        "arm": arm,
        "instance_id": i,
        "start": begin,
        "end": stamp(),
        "seconds": round(time.monotonic() - started, 3),
        "exit_status": status,
        "limit_reason": response.get("limit_reason"),
        "origin": origin,
        "mode": mode,
        "head": row["base_commit"],
        "image": row["image"],
        "checkpoint": solver.checkpoints,
        "cost_units": round(model.spent * UNITS_PER_USD),
        "calls": model.calls,
        "compactions": model.compactions,
        "context_chars_saved": sum(e.get("chars_saved", 0) for e in events),
        "preflight": response.get("preflight"),
        "sha256": sha(patch.encode()),
        "raw_sha256": sha(raw.encode()),
        "usage_sha256": sha(model.ledger.read_bytes()),
        "events_sha256": sha((folder / "events.json").read_bytes()),
        "nonempty": bool(patch),
    }
    emit(folder / "result.json", record)
    return record


def checked(row: dict, arm: str) -> tuple[dict, bytes]:
    folder = OUT / arm / row["instance_id"]
    r = read(folder / "result.json")
    patch = (folder / "candidate.patch").read_bytes()
    if (
        (r["arm"], r["instance_id"], r["head"], r["image"])
        != (arm, row["instance_id"], row["base_commit"], row["image"])
        or r["sha256"] != sha(patch)
        or r["raw_sha256"] != sha((folder / "draft.patch").read_bytes())
        or r["usage_sha256"] != sha((folder / "usage.jsonl").read_bytes())
        or r["events_sha256"] != sha((folder / "events.json").read_bytes())
        or r["nonempty"] != bool(patch)
    ):
        raise ValueError("Unverified draft")
    return r, patch


def verify_receipts(rows: list[dict], ledger: Ledger13) -> dict:
    totals = {}
    with closing(sqlite3.connect(ledger.path.as_uri() + "?mode=ro", uri=True)) as db:
        for arm in ARMS:
            amount, calls, pending = 0, 0, 0
            for row in rows:
                case = row["instance_id"]
                info, _ = checked(row, arm)
                usage = (OUT / arm / case / "usage.jsonl").read_bytes().splitlines()
                tickets = db.execute(
                    "SELECT reserved,cost FROM requests WHERE phase=? AND instance=? ORDER BY id", (arm, case)
                ).fetchall()
                if len(usage) != len(tickets) or not 0 < len(tickets) <= CALLS or info["calls"] != len(tickets):
                    raise ValueError("Unmatched request count")
                cost = 0
                for n, (raw, (reserved, paid)) in enumerate(zip(usage, tickets, strict=True), 1):
                    item = json.loads(raw)
                    if cost >= TURN_BUDGET or cost + reserved > CASE_CAP or item["call"] != n or item["phase"] != arm:
                        raise ValueError("Inconsistent reservation")
                    if paid is None:
                        pending += 1
                        if item["status"] == "ok" or n != len(tickets):
                            raise ValueError("Unresolved receipt")
                    elif paid != 3 * item["input_tokens"] + 18 * item["output_tokens"] or paid > reserved:
                        raise ValueError("Unexpected usage charge")
                    cost += reserved if paid is None else paid
                    if round(item["cumulative_usd"] * UNITS_PER_USD) != cost:
                        raise ValueError("Changed usage amount")
                if cost != info["cost_units"]:
                    raise ValueError("Mismatched ledger")
                amount += cost
                calls += len(tickets)
            if amount > ARM_CAP:
                raise ValueError("Excessive group spend")
            totals[arm] = {"calls": calls, "cost_units": amount, "pending": pending}
    total = PRIOR + sum(x["cost_units"] for x in totals.values())
    if round(ledger.spent() * UNITS_PER_USD) != total or total > MAX_UNITS:
        raise ValueError("Changed project balance")
    return {"groups": totals, "project_units": total}


def payload(rows: list[dict], arm: str) -> bytes:
    data = []
    for row in rows:
        _, patch = checked(row, arm)
        data.append(
            json.dumps(
                {
                    "instance_id": row["instance_id"],
                    "model_name_or_path": f"a7-v13-{BATCH}-{arm}",
                    "model_patch": patch.decode("utf8"),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    return "".join(data).encode()


@app.command()
def freeze() -> None:
    """Verify and seal every first-pass result verbatim before invoking a separate scorer."""
    rows = verify_plan()
    ids = [r["instance_id"] for r in rows]
    audit = verify_receipts(rows, Ledger13(ROOT, ids))
    files = {arm: payload(rows, arm) for arm in ARMS}
    folder = OUT / "frozen"
    folder.mkdir()
    for arm, data in files.items():
        part = folder / arm
        part.mkdir()
        write_new(part / "predictions.jsonl", data)
        if (part / "predictions.jsonl").read_bytes() != payload(rows, arm):
            raise ValueError("Frozen bytes changed")
        write_new(part / "predictions.sha256", (sha(data) + "\n").encode("ascii"))
    emit(
        folder / "both.json",
        {
            "split": "dev",
            "ids": ids,
            "frozen": stamp(),
            "plan_sha256": sha((OUT / "plan.json").read_bytes()),
            "hashes": {k: sha(v) for k, v in files.items()},
            "audit": audit,
        },
    )
    print("Both sealed", audit, flush=True)


@app.command()
def audit() -> None:
    """Recheck the complete seal after evaluation, without reading any evaluation data."""
    rows = verify_plan()
    ids = [r["instance_id"] for r in rows]
    folder = OUT / "frozen"
    marker = read(folder / "both.json")
    if (
        marker["ids"] != ids
        or marker["plan_sha256"] != sha((OUT / "plan.json").read_bytes())
        or marker["audit"] != verify_receipts(rows, Ledger13(ROOT, ids))
    ):
        raise ValueError("Changed audit or selection")
    for arm in ARMS:
        data = payload(rows, arm)
        if data != (folder / arm / "predictions.jsonl").read_bytes() or sha(data) != marker["hashes"][arm]:
            raise ValueError("Changed predictions")
    print("Verified", marker["audit"])


@app.command()
def generate() -> None:
    """Resume only never-started tasks. A partially completed case must be audited."""
    if sys.flags.optimize or os.getenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT") != "1":
        raise ValueError("Expected a single-attempt environment")
    if (OUT / "frozen").exists():
        raise FileExistsError("Batch already sealed")
    logging.disable(logging.CRITICAL)
    rows = verify_plan()
    ledger = Ledger13(ROOT, [r["instance_id"] for r in rows])
    failures = 0
    print("Dev only", len(rows), "pairs. Initial project USD", ledger.spent(), flush=True)
    with ThreadPoolExecutor(2) as pool:
        for arm in ARMS:
            for start in range(0, len(rows), 2):
                work = []
                for row in rows[start : start + 2]:
                    folder = OUT / arm / row["instance_id"]
                    if folder.exists():
                        checked(row, arm)
                    else:
                        work.append(pool.submit(solve, row, arm, ledger))
                for job in work:
                    info = job.result()
                    failures += int(info["exit_status"] == "ProviderError" or not info["calls"])
                    print(
                        stamp(),
                        arm,
                        info["instance_id"],
                        info["exit_status"],
                        info["origin"],
                        info["mode"],
                        info["calls"],
                        "calls, group job USD",
                        info["cost_units"] / UNITS_PER_USD,
                        "project including reserves",
                        ledger.spent(),
                        flush=True,
                    )
                if failures >= 2:
                    raise SystemExit("Paused on transport or budget errors")
    verify_plan()
    print("All attempts complete", verify_receipts(rows, ledger), flush=True)


if __name__ == "__main__":
    app()
