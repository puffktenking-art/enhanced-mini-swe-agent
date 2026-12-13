"""Replay only the historical model's first dev drafts. This checks delivery, not repair correctness."""

import base64
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v10.sandbox import cases, sandbox
from minisweagent.agents.default import DefaultAgent
from minisweagent.enhanced.v10.agent import CheckpointAgent
from minisweagent.models.test_models import DeterministicModel, make_output

ROOT = Path(__file__).resolve().parents[3]
DRAFTS_SHA = "033fc83277ed8b298cf582db5c0d25d5d47b2e0e3aab958314fe34d01cf7d840"


def run_one(row: dict, draft: str) -> dict:
    encoded = base64.b64encode(draft.encode()).decode("ascii")
    command = f"printf %s {encoded} | base64 -d | git apply -" if draft else "true"
    record = {"instance_id": row["instance_id"], "draft": bool(draft)}
    for label, cls in (("control", DefaultAgent), ("recovery", CheckpointAgent)):
        with sandbox(row) as env:
            model = DeterministicModel(outputs=[make_output("replay", [{"command": command}])])
            agent = cls(model, env, system_template="Offline replay", instance_template="{{task}}", step_limit=1)
            result = agent.run(task=row["problem_statement"])
            if result["exit_status"] != "LimitsExceeded" or agent.messages[-2]["extra"]["returncode"] != 0:
                raise RuntimeError("Draft replay failed")
            current = env.execute({"command": "git diff --no-ext-diff --no-renames HEAD -- | base64 -w0"})
            if current["returncode"] or bool(current["output"].strip()) != bool(draft):
                raise RuntimeError("Working tree mismatch")
            patch = result["submission"]
            if patch and patch.encode() != base64.b64decode(current["output"].strip(), validate=True):
                raise RuntimeError("Different source diff returned")
            record[label] = bool(patch)
            if label == "recovery":
                record["status"] = agent.checkpoints["status"]
    return record


def main(name: str, workers: int = typer.Option(3, min=1, max=4)) -> None:
    if not re.fullmatch(r"replay-[a-z0-9-]+", name):
        raise ValueError("Use a new replay-* name")
    data = (ROOT / "runs/v9/original-drafts/predictions.jsonl").read_bytes()
    if hashlib.sha256(data).hexdigest() != DRAFTS_SHA:
        raise ValueError("Missing or changed original development drafts")
    rows = cases(ROOT)
    drafts = {d["instance_id"]: d["model_patch"] for d in map(json.loads, data.splitlines())}
    if set(drafts) != {r["instance_id"] for r in rows}:
        raise ValueError("Expected dev cases only")
    out = ROOT / "runs/v10" / name
    out.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run_one, rows, [drafts[r["instance_id"]] for r in rows]))
    counts = {key: sum(record[key] for record in results) for key in ("draft", "control", "recovery")}
    summary = {"drafts_sha256": DRAFTS_SHA, "mode": "offline_forced_limit", "counts": counts, "results": results}
    (out / "report.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(counts)
    if counts["control"] or any(r["recovery"] and not r["draft"] for r in results):
        raise RuntimeError("Incorrect recovery on empty input")


if __name__ == "__main__":
    typer.run(main)
