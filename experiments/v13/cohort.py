"""Use only first-pass developer receipts, before looking at any official outcomes."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v10.model import CALLS, CASE_CAP, SECONDS
from experiments.v10.sandbox import cases
from experiments.v13.model import TURN_BUDGET
from minisweagent.enhanced.v10.agent import CheckpointAgent
from minisweagent.enhanced.v13.agent import BudgetAgent

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO.parent
WORK = ROOT / "runs/v13"
INPUT = ROOT / "runs/v10/dev-01"
CONFIG = REPO / "src/minisweagent/config/benchmarks/swebench.yaml"
SETTINGS = yaml.safe_load(CONFIG.read_bytes())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def emit(path: Path, record: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(record, f, indent=2, allow_nan=False)
        f.write("\n")


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def diagnostic(meta: dict, records: list[dict]) -> dict:
    units = 0
    crossed = None
    for n, receipt in enumerate(records, 1):
        if receipt["call"] != n or receipt["status"] != "ok" or receipt["phase"] != "v10":
            raise ValueError("Unverified development receipt")
        units += 3 * receipt["input_tokens"] + 18 * receipt["output_tokens"]
        if round(receipt["cumulative_usd"] * UNITS_PER_USD) != units:
            raise ValueError("Unverified running total")
        if units >= TURN_BUDGET and crossed is None:
            crossed = n
    if len(records) != meta["calls"] or round(meta["cost_usd"] * UNITS_PER_USD) != units:
        raise ValueError("Unverified development total")
    checkpoint = meta["checkpoints"]
    reason = "complete"
    if crossed is not None and crossed < len(records):
        if checkpoint["status"] != "valid" or "step" not in checkpoint:
            reason = "no_final_checkpoint"
        elif checkpoint["step"] > crossed:
            reason = "last_change_after_cutoff"
        else:
            reason = "last_change_within_cutoff"
    return {
        "reason": reason,
        "cutoff": crossed,
        "calls": len(records),
        "changes": checkpoint["changes"],
        "last_step": checkpoint.get("step"),
        "selected": reason in {"last_change_after_cutoff", "no_final_checkpoint"},
    }


def cohort() -> tuple[list[dict], dict]:
    evidence = {}
    selected = []
    for row in cases(ROOT):
        i = row["instance_id"]
        folder = INPUT / i
        data = (folder / "usage.jsonl").read_bytes()
        raw = (folder / "result.json").read_bytes()
        meta = json.loads(raw)
        if (i, row["base_commit"], row["image"]) != (meta["instance_id"], meta["base_commit"], meta["image"]):
            raise ValueError("Unexpected development baseline")
        info = diagnostic(meta, [json.loads(s) for s in data.splitlines()])
        evidence[i] = info | {"receipts_sha256": sha(data), "metadata_sha256": sha(raw)}
        if info["selected"]:
            selected.append(row)
    return selected, evidence


def agent(arm: str, model, env) -> CheckpointAgent:
    options = dict(
        structured_issue=True,
        local_issue_analysis=False,
        visible_test_feedback=False,
        step_limit=CALLS,
        cost_limit=CASE_CAP / UNITS_PER_USD,
        wall_time_limit_seconds=SECONDS,
        output_path=None,
    )
    if arm == "control":
        return CheckpointAgent(model, env, **(SETTINGS["agent"] | options))
    if arm == "member-a":
        return BudgetAgent(model, env, turn_budget=TURN_BUDGET / UNITS_PER_USD, **options)
    raise ValueError("Unknown comparison group")
