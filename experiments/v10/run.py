"""Generate one unattended, budget-capped batch from the public development projection."""

import hashlib
import json
import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

import typer
import yaml

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v7.model import MODEL
from experiments.v10.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, SECONDS, DevLedger, DevModel
from experiments.v10.sandbox import cases, sandbox
from experiments.v10.score import Run
from minisweagent.enhanced.v10.agent import CheckpointAgent

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "src/minisweagent/config/benchmarks/swebench.yaml"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf8") as fp:
        json.dump(data, fp, indent=2, sort_keys=True, allow_nan=False)


def plan(workers: int) -> dict:
    src = REPO / "src/minisweagent"
    files = [
        CONFIG,
        src / "agents/default.py",
        src / "enhanced/task_agent.py",
        REPO / "experiments/v7/model.py",
        REPO / "experiments/v7/ledger.py",
        *(src / "enhanced/v10").glob("*.py"),
        *Path(__file__).parent.glob("*.py"),
    ]
    return {
        "split": "dev",
        "model": MODEL,
        "step_limit": CALLS,
        "case_units": CASE_CAP,
        "prior_units": PRIOR,
        "batch_ceiling_units": BATCH_CAP,
        "units_per_dollar": UNITS_PER_USD,
        "workers": workers,
        "seconds": SECONDS,
        "mode": "unassisted, compact issue, no extra test controller, checkpoint on limit or format failure",
        "source": {p.relative_to(REPO).as_posix(): sha(p.read_bytes()) for p in files},
    }


def solve(row: dict, out: Path, config: dict, ledger: DevLedger) -> dict:
    out.mkdir(exist_ok=False)
    started = time.monotonic()
    with sandbox(row) as env:
        model = DevModel(out, config["model"], ledger)
        agent = CheckpointAgent(
            model,
            env,
            **(
                config["agent"]
                | {
                    "structured_issue": True,
                    "local_issue_analysis": False,
                    "visible_test_feedback": False,
                    "step_limit": CALLS,
                    "cost_limit": CASE_CAP / UNITS_PER_USD,
                    "wall_time_limit_seconds": SECONDS,
                    "output_path": None,
                }
            ),
        )
        try:
            result = agent.run(task=row["problem_statement"])
        except RuntimeError:
            # A provider error is never a successful submission. Do not log exception text or retry paid requests.
            entries = [json.loads(line) for line in model.ledger.read_bytes().splitlines()]
            if not entries or entries[-1]["status"] == "ok":
                raise
            result = {"exit_status": "ProviderError", "submission": ""}
    status = result["exit_status"]
    patch = result.get("submission", "").encode("utf8")
    if not patch.strip():
        patch = b""
    origin = "empty"
    if patch:
        if status == "Submitted":
            origin = "explicit"
        elif result.get("submission_origin") == "checkpoint" and agent.checkpoints["sha256"] == sha(patch):
            origin = "checkpoint"
        else:
            raise ValueError("Unattributed patch")
    record = {k: row[k] for k in ("instance_id", "base_commit", "image")}
    record.update(
        sha256=sha(patch),
        exit_status=status,
        origin=origin,
        calls=model.calls,
        cost_usd=model.spent,
        seconds=round(time.monotonic() - started, 3),
        checkpoints=agent.checkpoints,
        limit_reason=result.get("limit_reason"),
        compactions=model.compactions,
    )
    (out / "candidate.patch").write_bytes(patch)
    write(out / "result.json", record)
    return record


def main(name: str, workers: int = typer.Option(4, min=1, max=4)) -> None:
    """Continue only untouched jobs. A partially written job requires an audit, never an automatic retry."""
    logging.disable(logging.CRITICAL)
    if os.getenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT") != "1":
        raise ValueError("Require single-attempt model requests")
    run = Run(REPO.parent, name)
    rows = cases(run.root)
    batch = run.directory / name
    ledger = DevLedger(run.root)
    config = yaml.safe_load(CONFIG.read_text(encoding="utf8"))
    policy = plan(workers)
    if not batch.exists():
        batch.mkdir()
        write(batch / "plan.json", {"locked": datetime.now(timezone.utc).isoformat(), "policy": policy})
    if json.loads((batch / "plan.json").read_bytes())["policy"] != policy:
        raise ValueError("Generation protocol changed")
    pending = []
    for row in rows:
        out = batch / row["instance_id"]
        if not out.exists():
            pending.append(row)
        elif (
            not (out / "result.json").is_file()
            or sha((out / "candidate.patch").read_bytes()) != json.loads((out / "result.json").read_bytes())["sha256"]
        ):
            raise ValueError("Incomplete or changed output")
    print("Dev jobs remaining", len(pending), "counted USD", ledger.spent(), flush=True)
    errors = 0
    finished = len(rows) - len(pending)
    with ThreadPoolExecutor(workers) as pool:
        active = set()
        while active or pending:
            while pending and len(active) < workers and errors < 2:
                row = pending.pop(0)
                active.add(pool.submit(solve, row, batch / row["instance_id"], config, ledger))
            if not active:
                break
            complete, active = wait(active, return_when=FIRST_COMPLETED)
            for future in complete:
                r = future.result()
                finished += 1
                errors += int(r["exit_status"] == "ProviderError")
                print(
                    finished,
                    "/23",
                    r["origin"],
                    r["exit_status"],
                    r["calls"],
                    "calls",
                    ledger.spent(),
                    "USD",
                    flush=True,
                )
    if pending:
        raise typer.Exit(2)
    if plan(workers) != policy:
        raise RuntimeError("Runner changed during generation")


if __name__ == "__main__":
    cli = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
    cli.command()(main)
    cli()
