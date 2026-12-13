"""One bounded inspection on weakly supported development drafts, with a pre-freeze proof."""

import json
import logging
import os
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

import typer
import yaml

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v10.run import CONFIG, write
from experiments.v10.sandbox import sandbox
from experiments.v10.score import ROOT, digest, encode
from experiments.v11.inspect_dev import batch
from experiments.v12.evaluate import audit_decision, evaluate
from experiments.v12.inputs import ALTS, RUN, protocol, read, routed_inputs
from experiments.v12.model import CALLS, CASE_CAP, PRIOR, SECONDS, WitnessLedger, WitnessModel
from experiments.v12.paired import PairedProbes, apply_indexed, verified_trials
from experiments.v12.score import ledger_totals, verified_source
from minisweagent.enhanced.v10.checkpoint import capture
from minisweagent.enhanced.v12.witness import SYSTEM, WitnessAgent
from minisweagent.enhanced.v101 import admit

REVIEW = {"inconclusive", "regression"}


def instruction(row: dict) -> str:
    lost = [
        name
        for name, status in row["alt"]["base"].items()
        if status == "passed" and row["alt"]["current"][name] == "failed"
    ]
    return (
        "PUBLIC REPORT\n"
        + row["problem_statement"]
        + "\n\nCURRENT DRAFT relative to HEAD (already applied to the index and the working tree)\n"
        + row["current"]
        + "\nExisting tests passing on original and failing on this draft:\n"
        + ("\n".join(lost[:8]) or "None observed")
        + "\n\nCheck the actual user entry point. Read existing examples and use PAIR before editing. "
        + "Inspect any listed regression with python -m pytest -o addopts= -q --tb=short. "
        + "If the draft already works, preserve it. Use git diff HEAD to see the entire patch."
    )


def attempt(row: dict, model: WitnessModel, folder: Path) -> tuple[str, str, str, list[dict]]:
    head = row["base_commit"]
    with ExitStack() as stack:
        env = stack.enter_context(sandbox(row))
        initial = apply_indexed(env, row["current"], head)
        if initial != row["alt"]["current_tree"]:
            raise ValueError("Workspace does not reproduce the selected source tree")
        pairs = PairedProbes(row, row["current"], env, initial, folder, stack)
        agent = WitnessAgent(
            model,
            env,
            check=pairs,
            system_template=SYSTEM,
            instance_template="{{ task }}",
            step_limit=CALLS,
            cost_limit=CASE_CAP / UNITS_PER_USD,
            wall_time_limit_seconds=SECONDS,
            output_path=None,
        )
        try:
            response = agent.run(task=instruction(row))
        except RuntimeError:
            receipts = [json.loads(line) for line in model.ledger.read_bytes().splitlines()]
            if not receipts or receipts[-1]["status"] == "ok":
                raise
            return "provider_error", "", "", pairs.trials
        status = response["exit_status"]
        if status == "Submitted":
            origin = "explicit"
            patch = response.get("submission", "")
        elif status in {"LimitsExceeded", "TimeExceeded", "RepeatedFormatError"}:
            origin = "checkpoint"
            patch = capture(env, expected_head=head)
        else:
            return status, "", "", pairs.trials
        if not patch.strip():
            return status, "", "", pairs.trials
        _, clean = admit(env, patch, origin=origin, expected_head=head)
        return status, origin, clean, pairs.trials


def solve(row: dict, ledger: WitnessLedger, config: dict) -> dict:
    started = time.monotonic()
    case = row["instance_id"]
    out = RUN.source / case
    out.mkdir(exist_ok=False)
    source, reason = "previous", row["route"]
    status, origin, patch = row["previous"]["exit_status"], row["previous"]["origin"], row["current"]
    calls, cost, exit_status, trials = 0, 0.0, "not_requested", []
    if row["route"] == "verified_alternative":
        source = "alternative"
        status, origin = "Submitted", "explicit"
        patch = (ALTS / case / "alternative.patch").read_bytes().decode()
    elif row["route"] in REVIEW:
        model = WitnessModel(out, config, ledger)
        exit_status, proposed_origin, proposal, trials = attempt(row, model, out)
        calls, cost = model.calls, model.spent
        if proposal:
            with (out / "proposal.patch").open("xb") as fp:
                fp.write(proposal.encode())
        accepted, reason = evaluate(row, proposal, trials, out)
        if accepted:
            source, patch, origin, status = "revision", proposal, proposed_origin, exit_status
        elif exit_status == "provider_error":
            reason = exit_status
    result = {k: row[k] for k in ("instance_id", "base_commit", "image")}
    result.update(
        origin=origin,
        sha256=digest(patch.encode()),
        exit_status=status,
        selection=source,
        status=reason,
        route=row["route"],
        evidence_sha256=row["seal"],
        trials=trials,
        review_exit=exit_status,
        calls=calls,
        cost_usd=cost,
        seconds=round(time.monotonic() - started, 3),
    )
    with (out / "candidate.patch").open("xb") as fp:
        fp.write(patch.encode())
    write(out / "result.json", result)
    return result


def verify_case(row: dict) -> dict:
    folder = RUN.source / row["instance_id"]
    r = read(folder / "result.json")
    raw = (folder / "candidate.patch").read_bytes()
    if (
        any(r[key] != row[key] for key in ("instance_id", "base_commit", "image", "route"))
        or r["evidence_sha256"] != row["seal"]
        or r["sha256"] != digest(raw)
        or r["calls"] > CALLS
        or r["cost_usd"] * UNITS_PER_USD > CASE_CAP
    ):
        raise ValueError("Unverified selection")
    verified_trials(folder, r["trials"])
    measured = (folder / "measurement.json").exists()
    accepted, reason = audit_decision(row, folder, r["trials"]) if measured else (False, "")
    if accepted:
        expected = (folder / "proposal.patch").read_bytes()
        selected = "revision"
        if row["route"] not in REVIEW or r["status"] != reason:
            raise ValueError("Unexpected model revision")
    elif row["alt"]["accepted"]:
        expected = (ALTS / row["instance_id"] / "alternative.patch").read_bytes()
        selected = "alternative"
    else:
        expected = row["current"].encode()
        selected = "previous"
    if selected != r["selection"] or raw != expected:
        raise ValueError("Selected bytes differ from verified decision")
    if row["route"] not in REVIEW and (r["calls"] or r["trials"]):
        raise ValueError("Unrequested model usage")
    return r


def certify(rows: list[dict], plan: dict) -> dict:
    if protocol(routed_inputs()) != plan or read(RUN.source / "plan.json") != plan:
        raise ValueError("Input or policy changed during the review")
    records = {row["instance_id"]: verify_case(row) for row in rows}
    total, ledger = ledger_totals(RUN, records)
    proof = {
        "split": "dev",
        "plan_sha256": digest((RUN.source / "plan.json").read_bytes()),
        "candidates": {
            case: {"result": digest((RUN.source / case / "result.json").read_bytes()), "patch": rec["sha256"]}
            for case, rec in records.items()
        },
        "total_units": total,
        "prior_units": PRIOR,
        "ledger_sha256": ledger,
    }
    path = RUN.source / "verified.json"
    if not path.exists():
        with path.open("xb") as fp:
            fp.write(encode(proof))
    if path.read_bytes() != encode(proof):
        raise ValueError("Different audit certificate")
    verified_source(RUN)
    print("Selection", dict(Counter(r["selection"] for r in records.values())), "cumulative USD", total / UNITS_PER_USD)
    return proof


def main(workers: int = typer.Option(3, min=1, max=4), preview: bool = False, audit_only: bool = False) -> None:
    """Preview the deterministic routing plan or run it once."""
    logging.disable(logging.CRITICAL)
    rows = routed_inputs()
    plan = protocol(rows)
    print("Development routes", dict(Counter(plan["route"].values())), flush=True)
    if preview:
        return
    if not RUN.source.exists() and not audit_only:
        RUN.source.mkdir()
        write(RUN.source / "plan.json", plan)
    if read(RUN.source / "plan.json") != plan:
        raise ValueError("Protocol changed")
    pending = []
    for row in rows:
        if (RUN.source / row["instance_id"]).exists():
            verify_case(row)
        else:
            pending.append(row)
    if pending:
        if audit_only or os.getenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT") != "1":
            raise ValueError("Only new single-attempt inspections are permitted")
        ledger = WitnessLedger(ROOT)
        config = yaml.safe_load(CONFIG.read_text(encoding="utf8"))["model"]
        batch(pending, workers, lambda r: solve(r, ledger, config), ledger)
    certify(rows, plan)


if __name__ == "__main__":
    app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
    app.command()(main)
    app()
