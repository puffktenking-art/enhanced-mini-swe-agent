"""Validate paired public evidence, repair demonstrable failures once, freeze selection separately."""

import json
import logging
import os
import time
from collections import Counter
from pathlib import Path

import typer
import yaml

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v9.workspace import package
from experiments.v10.run import CONFIG, write
from experiments.v10.sandbox import sandbox
from experiments.v10.score import ROOT, digest, encode
from experiments.v11.checks import apply_source, compare, sources
from experiments.v11.inspect_dev import CHECKS, FROZEN, WORK, batch, hashes, inputs, policy, read_checks
from experiments.v11.model import CALLS, CASE_CAP, SECONDS, ReviewLedger, ReviewModel
from experiments.v11.score import Batch
from experiments.v11.visible import measure, replay
from minisweagent.agents.default import DefaultAgent
from minisweagent.enhanced.v10.checkpoint import capture
from minisweagent.enhanced.v11.gate import choose
from minisweagent.enhanced.v11.review import SYS, opportunities, task
from minisweagent.enhanced.v101 import admit

VISIBLE = WORK / "visible-01"
RUN = Batch(ROOT, "dev-01")
OUT = RUN.directory / RUN.name


def evidence(row: dict) -> tuple[dict, dict, dict]:
    checks, scripts = read_checks(row)
    folder = VISIBLE / row["instance_id"]
    if not all((folder / name).is_file() for name in ("plan.json", "base.json", "draft.json", "summary.json")):
        raise ValueError("Wait for the complete paired visible evaluation")
    visible = replay(row, row["patch"], VISIBLE)
    if visible["sha256"] != row["record"]["sha256"]:
        raise ValueError("Unverified visible evidence")
    return visible, checks, scripts


def lock(rows: list[dict]) -> dict:
    protocol = policy(rows)
    if json.loads((CHECKS / "policy.json").read_bytes()) != protocol:
        raise ValueError("Check protocol changed")
    files = [
        "experiments/v11/run.py",
        "experiments/v11/visible.py",
        "experiments/v11/score.py",
        "experiments/v9/repository.py",
        "src/minisweagent/enhanced/v11/gate.py",
        "src/minisweagent/enhanced/v11/review.py",
        "src/minisweagent/agents/default.py",
    ]
    return {
        "split": "dev",
        "input": FROZEN,
        "check_protocol": protocol,
        "code": hashes(files),
        "evidence": {row["instance_id"]: digest(encode({"items": evidence(row)})) for row in rows},
    }


def candidate(row: dict, model: ReviewModel, instruction: str, checks: dict) -> tuple[str, str, str]:
    """Start from the frozen draft. An invalid review submission can never replace it."""
    remaining = max(1, int(SECONDS - checks["seconds"]))
    model.deadline = min(model.deadline, time.monotonic() + remaining)
    previous = round(checks["cost_usd"] * UNITS_PER_USD)
    with sandbox(row) as env:
        apply_source(env, row["patch"], row["base_commit"])
        agent = DefaultAgent(
            model,
            env,
            system_template=SYS,
            instance_template="{{ task }}",
            step_limit=CALLS - checks["calls"],
            cost_limit=(CASE_CAP - previous) / UNITS_PER_USD,
            wall_time_limit_seconds=remaining,
            output_path=None,
        )
        try:
            response = agent.run(task=instruction)
        except RuntimeError:
            receipts = [json.loads(line) for line in model.ledger.read_bytes().splitlines()]
            if not receipts or receipts[-1]["status"] == "ok":
                raise
            return "provider_error", "", ""
        status = response["exit_status"]
        if status in {"LimitsExceeded", "TimeExceeded", "RepeatedFormatError"}:
            patch = capture(env, expected_head=row["base_commit"])
            origin = "checkpoint"
        elif status == "Submitted":
            patch = response.get("submission", "")
            origin = "explicit"
        else:
            return status, "", ""
        if not patch.strip():
            return status, "", ""
        _, result = admit(env, patch, origin=origin, expected_head=row["base_commit"])
        return status, origin, result


def validate_revision(
    row: dict, proposal: str, visible: dict, checks: dict, scripts: dict, folder: Path
) -> tuple[bool, str]:
    if not proposal or proposal == row["patch"]:
        return False, "no_new_source"
    if digest(encode(scripts)) != checks["checks_sha256"]:
        raise ValueError("Check content changed")
    # Neither the agent's checkout nor its own test output is used to measure the revision.
    results = measure(row, proposal, visible["targets"], folder / "revision-visible")
    packages = {package(name) for name in sources(row["patch"])}
    after = compare(row, proposal, scripts, packages, folder / "revision-checks")
    probes = [probe | {"revision": after[probe["name"]]["status"]} for probe in checks["probes"]]
    accepted, reason = choose(base=visible["base"], draft=visible["draft"], revision=results, probes=probes)
    write(
        folder / "review.json",
        {
            "probes": probes,
            "visible": results,
            "accepted": accepted,
            "reason": reason,
            "revision_sha256": digest(proposal.encode()),
        },
    )
    return accepted, reason


def decide(row: dict, config: dict, ledger: ReviewLedger, seal: str) -> dict:
    started = time.monotonic()
    case = row["instance_id"]
    visible, checks, scripts = evidence(row)
    if digest(encode({"items": (visible, checks, scripts)})) != seal:
        raise ValueError("Changed evidence")
    folder = OUT / case
    folder.mkdir()
    lost, broken = opportunities(visible["base"], visible["draft"], checks["probes"])
    keep = row["record"]
    accepted, reason, status, proposed_origin = False, "no_reproducible_failure", "not_requested", ""
    calls, cost = checks["calls"], checks["cost_usd"]
    patch = row["patch"]
    if (lost or broken) and checks["seconds"] < SECONDS and calls < CALLS and cost * UNITS_PER_USD < CASE_CAP:
        model = ReviewModel(folder, config, ledger)
        instruction = task(row["problem_statement"], patch, lost, broken, scripts)
        status, proposed_origin, proposal = candidate(row, model, instruction, checks)
        calls += model.calls
        cost += model.spent
        if proposal:
            with (folder / "revision.patch").open("xb") as stream:
                stream.write(proposal.encode())
        accepted, reason = validate_revision(row, proposal, visible, checks, scripts, folder)
        if accepted:
            patch = proposal
        if status == "provider_error":
            reason = status
    elif lost or broken:
        reason = "check_budget_exhausted"
    record = {key: row[key] for key in ("instance_id", "base_commit", "image")}
    record.update(
        sha256=digest(patch.encode()),
        origin=proposed_origin if accepted else keep["origin"],
        exit_status=status if accepted else keep["exit_status"],
        status=reason,
        accepted=accepted,
        review_exit=status,
        draft_sha256=keep["sha256"],
        evidence_sha256=seal,
        visible_regressions=len(lost),
        failing_checks=broken,
        calls=calls,
        cost_usd=round(cost, 8),
        seconds=round(time.monotonic() - started + checks["seconds"], 3),
    )
    with (folder / "candidate.patch").open("xb") as stream:
        stream.write(patch.encode())
    write(folder / "result.json", record)
    return record


def verify_case(row: dict, seal: str) -> dict:
    folder = OUT / row["instance_id"]
    record = json.loads((folder / "result.json").read_bytes())
    patch = (folder / "candidate.patch").read_bytes()
    if (
        record["evidence_sha256"] != seal
        or record["draft_sha256"] != row["record"]["sha256"]
        or record["sha256"] != digest(patch)
        or record["accepted"] != (patch != row["patch"].encode())
    ):
        raise ValueError("Inconsistent selection")
    if record["accepted"]:
        visible, checks, _ = evidence(row)
        review = json.loads((folder / "review.json").read_bytes())
        if (
            patch != (folder / "revision.patch").read_bytes()
            or review["revision_sha256"] != record["sha256"]
            or [{k: p[k] for k in ("name", "kind", "base", "draft")} for p in review["probes"]] != checks["probes"]
            or choose(base=visible["base"], draft=visible["draft"], revision=review["visible"], probes=review["probes"])
            != (True, record["status"])
        ):
            raise ValueError("Unverified improvement")
    return record


def main(workers: int = typer.Option(3, min=1, max=4), audit_only: bool = False) -> None:
    logging.disable(logging.CRITICAL)
    rows = inputs()
    plan = lock(rows)
    if not OUT.exists() and not audit_only:
        OUT.mkdir()
        write(OUT / "plan.json", plan)
    if json.loads((OUT / "plan.json").read_bytes()) != plan:
        raise ValueError("Review policy changed")
    pending = []
    for row in rows:
        if (OUT / row["instance_id"]).exists():
            verify_case(row, plan["evidence"][row["instance_id"]])
        else:
            pending.append(row)
    if pending and (audit_only or os.getenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT") != "1"):
        raise ValueError("Only single-attempt model requests may start a review")
    ledger = ReviewLedger(ROOT)
    config = yaml.safe_load(CONFIG.read_text(encoding="utf8"))["model"]
    batch(pending, workers, lambda row: decide(row, config, ledger, plan["evidence"][row["instance_id"]]), ledger)
    if lock(inputs()) != plan:
        raise ValueError("Review protocol changed during generation")
    records = [verify_case(row, plan["evidence"][row["instance_id"]]) for row in rows]
    counted = sum(round(r["cost_usd"] * UNITS_PER_USD) for r in records) + plan["check_protocol"]["prior"]
    if counted != round(ledger.spent() * UNITS_PER_USD):
        raise ValueError("Reconcile all model reservations before scoring")
    print(dict(Counter(r["status"] for r in records)), "cumulative USD", ledger.spent())


if __name__ == "__main__":
    app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
    app.command()(main)
    app()
