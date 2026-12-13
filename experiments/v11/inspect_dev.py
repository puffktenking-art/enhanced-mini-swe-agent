"""One independent public check suite per frozen draft, with no task-specific rules."""

import json
import logging
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import typer
import yaml

from experiments.v9.workspace import package
from experiments.v10.run import CONFIG, REPO, write
from experiments.v10.sandbox import cases, sandbox
from experiments.v10.score import ROOT, Run, digest, encode, verify
from experiments.v11.checks import (
    SCHEMA,
    SLOTS,
    accepted_scripts,
    compare,
    excerpt,
    execute,
    freeze_checks,
    prompt,
    sources,
)
from experiments.v11.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, ReviewLedger, ReviewModel
from minisweagent.exceptions import LimitsExceeded

INPUT = Run(ROOT, "dev-01-source")
FROZEN = "4f1a198479042f021e235abfb36bd2e5b7226156952d631bfa4406253faacde9"
WORK = ROOT / "runs/v11"
CHECKS = WORK / "checks-01"
SMOKE = WORK / "probe-smoke-01"


def inputs() -> list[dict]:
    manifest = verify(INPUT)
    if manifest["sha256"] != FROZEN:
        raise ValueError("Expected the complete unassisted development snapshot")
    records = {case["instance_id"]: case for case in manifest["cases"]}
    result = []
    for row in cases(ROOT):
        case = row["instance_id"]
        record = records[case]
        patch = (INPUT.frozen / case / "candidate.patch").read_bytes()
        if digest(patch) != record["sha256"] or any(record[k] != row[k] for k in ("base_commit", "image")):
            raise ValueError("Draft identity changed")
        result.append(row | {"patch": patch.decode(), "record": record})
    return result


def hashes(paths: list[str]) -> dict[str, str]:
    return {path: digest((REPO / path).read_bytes()) for path in paths}


def policy(rows: list[dict]) -> dict:
    files = [
        "experiments/v11/inspect_dev.py",
        "experiments/v11/checks.py",
        "experiments/v11/model.py",
        "experiments/v10/sandbox.py",
        "experiments/v10/model.py",
        "experiments/v9/probe.py",
        "experiments/v9/workspace.py",
        "experiments/v7/model.py",
        "experiments/v7/ledger.py",
        "src/minisweagent/enhanced/v101/submission.py",
        "src/minisweagent/enhanced/v101/__init__.py",
        "src/minisweagent/enhanced/v10/checkpoint.py",
        "src/minisweagent/config/benchmarks/swebench.yaml",
    ]
    return {
        "split": "dev",
        "input": FROZEN,
        "prior": PRIOR,
        "case_cap": CASE_CAP,
        "total_cap": BATCH_CAP,
        "calls": CALLS,
        "code": hashes(files),
        "smoke": {row["instance_id"]: digest((SMOKE / row["instance_id"] / "probe.json").read_bytes()) for row in rows},
    }


def inspect_one(row: dict, config: dict, ledger: ReviewLedger) -> dict:
    started = time.monotonic()
    case = row["instance_id"]
    out = CHECKS / case
    out.mkdir()
    script_map, before, after = {}, {}, {}
    locations = sources(row["patch"])
    packages = {package(path) for path in locations}
    smoke = json.loads((SMOKE / case / "probe.json").read_bytes())
    status, contract, request_hash = "unsupported_runtime", "", ""
    model = ReviewModel(out, config, ledger)
    if smoke["status"] == "passed":
        with sandbox(row) as env:
            context = excerpt(env, locations)
            text = prompt(row["problem_statement"], context, packages)
            request_hash = digest(text.encode())
            try:
                plan = model.complete_json(text, SCHEMA)
            except LimitsExceeded:
                status = "budget"
            except ValueError:
                status = "invalid_response"
            except RuntimeError:
                status = "provider_error"
            else:
                contract = plan["contract"][:600]
                script_map = accepted_scripts(plan, packages)
                status = "ready" if script_map else "no_valid_checks"
            checks_hash = freeze_checks(out, script_map)
            before = execute(env, script_map, packages, out / "base")
        after = compare(row, row["patch"], script_map, packages, out / "draft")
    else:
        checks_hash = freeze_checks(out, {})
    probes = [
        {"name": key, "kind": SLOTS[key], "base": before[key]["status"], "draft": after[key]["status"]}
        for key in script_map
    ]
    result = {
        "instance_id": case,
        "draft_sha256": row["record"]["sha256"],
        "status": status,
        "request_sha256": request_hash,
        "contract": contract,
        "checks_sha256": checks_hash,
        "probes": probes,
        "calls": model.calls,
        "cost_usd": model.spent,
        "seconds": round(time.monotonic() - started, 3),
    }
    write(out / "summary.json", result)
    return result


def read_checks(row: dict) -> tuple[dict, dict]:
    out = CHECKS / row["instance_id"]
    result = json.loads((out / "summary.json").read_bytes())
    data = (out / "checks.json").read_bytes()
    scripts = json.loads(data)
    if (
        result["instance_id"] != row["instance_id"]
        or result["draft_sha256"] != row["record"]["sha256"]
        or digest(data) != result["checks_sha256"]
        or set(scripts) != {item["name"] for item in result["probes"]}
        or len(scripts) != len(result["probes"])
    ):
        raise ValueError("Unverified checks")
    for item in result["probes"]:
        key = item["name"]
        if key not in SLOTS or item["kind"] != SLOTS[key]:
            raise ValueError("Unexpected check type")
        for side in ("base", "draft"):
            stored = json.loads((out / side / key / "probe.json").read_bytes())
            if stored["status"] != item[side]:
                raise ValueError("Changed check evidence")
    return result, scripts


def batch(rows: list[dict], workers: int, job, ledger: ReviewLedger) -> None:
    pending = iter(rows)
    errors = done = 0
    with ThreadPoolExecutor(workers) as pool:
        active = set()
        while True:
            while len(active) < workers and errors < 2:
                row = next(pending, None)
                if row is None:
                    break
                active.add(pool.submit(job, row))
            if not active:
                break
            finished, active = wait(active, return_when=FIRST_COMPLETED)
            for future in finished:
                r = future.result()
                errors += int(r["status"] == "provider_error")
                done += 1
                print(done, "/", len(rows), r["status"], r["calls"], "calls", ledger.spent(), "USD", flush=True)
    if done < len(rows):
        raise typer.Exit(2)


def main(workers: int = typer.Option(3, min=1, max=4)) -> None:
    """Generate one suite per supported runtime, then replay the identical bytes against both revisions."""
    logging.disable(logging.CRITICAL)
    rows = inputs()
    current = policy(rows)
    if not CHECKS.exists():
        CHECKS.mkdir()
        write(CHECKS / "policy.json", current)
    if json.loads((CHECKS / "policy.json").read_bytes()) != current:
        raise ValueError("Check generation protocol changed")
    pending = []
    for row in rows:
        if (CHECKS / row["instance_id"]).exists():
            read_checks(row)
        else:
            pending.append(row)
    ledger = ReviewLedger(ROOT)
    config = yaml.safe_load(CONFIG.read_text(encoding="utf8"))["model"]
    batch(pending, workers, lambda r: inspect_one(r, config, ledger), ledger)
    if policy(inputs()) != current:
        raise ValueError("Changed check protocol")
    evidence = [read_checks(row)[0] for row in rows]
    print(dict(Counter(r["status"] for r in evidence)), "evidence", digest(encode({"rows": evidence})))


if __name__ == "__main__":
    app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
    app.command()(main)
    app()
