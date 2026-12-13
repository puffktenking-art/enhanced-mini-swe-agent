"""Lock, diagnose and review only the five prespecified high-risk development cases."""

import json
import logging
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import typer

from experiments.v7.ledger import DEADLINE, MAX_UNITS
from experiments.v7.model import MODEL
from experiments.v10.model import reservation
from experiments.v11.model import parse_review
from experiments.v13.cohort import CONFIG, REPO, ROOT, SETTINGS, emit, read, sha, stamp
from experiments.v13.run import write_new
from experiments.v131.baseline import folder, inspect
from experiments.v131.diagnose import SCHEMA, observe, passed, request, route, valid
from experiments.v131.inputs import BASELINE, FIRST, OUT, WORK, drafts, original
from experiments.v131.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, TURN_BUDGET, Ledger131, Model131
from experiments.v131.repair import inspect_patch, solve

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def protocol() -> tuple[dict, list[dict]]:
    rows = drafts()
    inputs = {}
    for row in rows:
        case = row["instance_id"]
        receipt = inspect(row)
        context = original(row, folder(row))
        payload = request(row, context)
        encoded = json.dumps(payload).encode()
        if (
            receipt != read(folder(row) / "summary.json")
            or reservation(payload) > CASE_CAP
            or re.search(rb"sk-[\w-]{12,}|-----BEGIN \w+ PRIVATE KEY-----|https://[^/ ]+:[^/ ]+@", encoded, re.I)
            or any("passed" not in side.values() for side in receipt["tests"].values())
        ):
            raise ValueError("Invalid development evidence or context")
        inputs[case] = {"request": sha(encoded), "summary": sha((folder(row) / "summary.json").read_bytes())}
    files = [CONFIG]
    for part in (
        "experiments/v7",
        "experiments/v9",
        "experiments/v10",
        "experiments/v101",
        "experiments/v11",
        "experiments/v12",
        "experiments/v13",
        "experiments/v131",
        "src/minisweagent",
    ):
        files.extend((REPO / part).rglob("*.py"))
    return {
        "split": "dev",
        "ids": list(inputs),
        "inputs": inputs,
        "baseline": BASELINE,
        "first": FIRST,
        "model": MODEL,
        "prior_units": PRIOR,
        "increment_cap": BATCH_CAP,
        "case_cap": CASE_CAP,
        "turn_budget": TURN_BUDGET,
        "calls": CALLS,
        "deadline": DEADLINE,
        "source": {p.relative_to(REPO).as_posix(): sha(p.read_bytes()) for p in sorted(files)},
        "control": "Frozen V12.1 on the identical five cases. No arm sees official outcomes.",
        "method": "Blind public assertions before draft review. On clean issue failure and neighbor success, "
        "preserve passing incumbent unless it lost original passes. Try V13, then at most one repair "
        "session on confirmed failures. Require both assertions, all passes on both trees, semantic change "
        "and independent replay. Always retain the incumbent on inconclusive evidence.",
        "metric": "Official resolved / 5 with both frozen. Report reuse and incremental cost separately.",
    }, rows


def verified() -> list[dict]:
    plan, rows = protocol()
    previous = read(OUT / "plan.json")
    previous.pop("locked")
    if plan != previous:
        raise ValueError("V13.1 plan drift")
    return rows


@app.command()
def lock() -> None:
    plan, _ = protocol()
    if (WORK / "total.sqlite").exists() or PRIOR + BATCH_CAP > MAX_UNITS or time.time() >= DEADLINE:
        raise ValueError("Budget or time conflict")
    emit(OUT / "plan.json", plan | {"locked": stamp()})
    print("Locked", len(plan["ids"]), "dev cases", sha((OUT / "plan.json").read_bytes()))


def start() -> tuple[list[dict], Ledger131]:
    if sys.flags.optimize or os.getenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT") != "1" or (OUT / "sealed.json").exists():
        raise ValueError("Expected a single-attempt environment and open run")
    logging.disable(logging.CRITICAL)
    rows = verified()
    return rows, Ledger131(ROOT, [r["instance_id"] for r in rows])


def classify(row: dict, plan: dict, status: dict) -> str:
    if not valid(plan, set(row["packages"])):
        return "invalid_check"
    return route(status.get("base", {}), status.get("current", {}), inspect(row)["lost"])


def diagnose_case(row: dict, ledger: Ledger131) -> dict:
    case = row["instance_id"]
    dest = OUT / "diagnose" / case
    if (dest / "decision.json").exists():
        return read(dest / "decision.json")
    if not (dest / "checks.json").exists():
        dest.mkdir(parents=True)
        model = Model131(dest, SETTINGS["model"], ledger, "diagnose")
        payload = request(row, original(row, folder(row)))
        if sha(json.dumps(payload).encode()) != read(OUT / "plan.json")["inputs"][case]["request"]:
            raise ValueError("Diagnosis request changed")
        try:
            proposal = parse_review(model._complete(payload), SCHEMA)
        except (RuntimeError, ValueError):
            if not model.ledger.read_bytes():
                raise
            proposal = {}
        emit(dest / "checks.json", proposal)
        emit(dest / "checks-seal.json", {"sha256": sha((dest / "checks.json").read_bytes()), "at": stamp()})
    plan = read(dest / "checks.json")
    if read(dest / "checks-seal.json")["sha256"] != sha((dest / "checks.json").read_bytes()):
        raise ValueError("Unsealed checks")
    status = {}
    if valid(plan, set(row["packages"])):
        for key, patch in (("base", ""), ("current", row["current"]), ("first", row["first"])):
            folder_ = dest / key
            record = folder_ / "status.json"
            status[key] = read(record) if record.exists() else observe(row, patch, plan, folder_, trace=True)
            if key == "base" and (status[key]["issue"], status[key]["neighbor"]) != ("failed", "passed"):
                break
    result = {
        "route": classify(row, plan, status),
        "status": status,
        "checks": sha((dest / "checks.json").read_bytes()),
        "usage": sha((dest / "usage.jsonl").read_bytes()),
    }
    emit(dest / "decision.json", result)
    return result


def fixed_inputs(row: dict) -> tuple[dict, dict]:
    case = row["instance_id"]
    dest = OUT / "diagnose" / case
    info = read(dest / "decision.json")
    plan = read(dest / "checks.json")
    if (
        read(OUT / "diagnosed.json")["decisions"][case] != sha((dest / "decision.json").read_bytes())
        or info["checks"] != sha((dest / "checks.json").read_bytes())
        or info["checks"] != read(dest / "checks-seal.json")["sha256"]
        or info["usage"] != sha((dest / "usage.jsonl").read_bytes())
        or info["route"] != classify(row, plan, info["status"])
    ):
        raise ValueError("Diagnosis changed")
    for key, observed in info["status"].items():
        if observed != read(dest / key / "status.json") or any(
            observed[tag] != read(dest / key / tag / "probe.json")["status"] for tag in ("issue", "neighbor")
        ):
            raise ValueError("Assertion evidence changed")
    return plan, info


@app.command()
def diagnose() -> None:
    rows, ledger = start()
    if (OUT / "diagnosed.json").exists():
        raise FileExistsError("Diagnosis already sealed")
    with ThreadPoolExecutor(2) as pool:
        for row, info in zip(rows, pool.map(diagnose_case, rows, [ledger] * len(rows)), strict=True):
            print(row["instance_id"], info["route"], info["status"], flush=True)
    verified()
    emit(
        OUT / "diagnosed.json",
        {
            "at": stamp(),
            "decisions": {
                row["instance_id"]: sha((OUT / "diagnose" / row["instance_id"] / "decision.json").read_bytes())
                for row in rows
            },
        },
    )
    print("Diagnosis locked. Project USD", ledger.spent(), flush=True)


def select(row: dict, ledger: Ledger131) -> dict:
    case = row["instance_id"]
    plan, info = fixed_inputs(row)
    root = OUT / "selection" / case
    if (root / "result.json").exists():
        return read(root / "result.json")
    root.mkdir(parents=True)
    patch, origin, reason = row["current"], "current", info["route"]
    if reason == "challenge":
        if passed(info["status"]["first"]):
            first = inspect_patch(row, row["first"], plan, root / "first")
            emit(root / "first" / "decision.json", first)
            if first["eligible"]:
                patch, origin, reason = row["first"], "first", "verified"
        if origin == "current":
            ledger.allow_repair(case)
            dest = OUT / "repair" / case
            dest.mkdir(parents=True)
            model = Model131(dest, SETTINGS["model"], ledger, "repair")
            try:
                revised, meta = solve(row, plan, info["status"], model, dest)
            except RuntimeError:
                records = model.ledger.read_bytes().splitlines()
                if not records or json.loads(records[-1])["status"] == "ok":
                    raise
                revised, meta = "", {"status": "provider_error"}
            write_new(dest / "proposal.patch", revised.encode())
            emit(dest / "run.json", meta)
            reason = meta["status"]
            if revised and revised != patch:
                decision = inspect_patch(row, revised, plan, root / "repair")
                emit(root / "repair" / "decision.json", decision)
                reason = decision["reason"]
                if decision["eligible"]:
                    patch, origin = revised, "repair"
    result = {
        "case": case,
        "selected": origin,
        "reason": reason,
        "sha256": sha(patch.encode()),
        "cost_units": ledger.case_units(case),
    }
    write_new(root / "candidate.patch", patch.encode())
    emit(root / "result.json", result)
    return result


@app.command()
def repair() -> None:
    rows, ledger = start()
    for row in rows:
        fixed_inputs(row)
    with ThreadPoolExecutor(2) as pool:
        for result in pool.map(select, rows, [ledger] * len(rows)):
            print(result, flush=True)
    verified()
    print("Completed. Project USD", ledger.spent(), flush=True)


if __name__ == "__main__":
    app()
