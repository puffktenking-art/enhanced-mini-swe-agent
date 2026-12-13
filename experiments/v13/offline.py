"""Controlled delivery stress test with real development checkouts, no API and no score labels."""

import base64
import json
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v10.sandbox import sandbox
from experiments.v13.cohort import ROOT, SETTINGS, WORK, agent, cohort, emit, sha, stamp
from minisweagent.enhanced.v13.context import view
from minisweagent.enhanced.v101 import admit
from minisweagent.models.test_models import DeterministicToolcallModel, make_toolcall_output

PRIOR_DRAFTS = "4f1a198479042f021e235abfb36bd2e5b7226156952d631bfa4406253faacde9"


def proof() -> Path:
    return WORK / f"offline-{sha(Path(__file__).read_bytes())[:16]}.json"


def action(index: int, command: str) -> dict:
    ident = f"call_{index}"
    tool = {
        "id": ident,
        "type": "function",
        "function": {"name": "bash", "arguments": json.dumps({"command": command})},
    }
    result = make_toolcall_output("", [tool], [{"command": command, "tool_call_id": ident}])
    result["extra"]["cost"] = 0.005
    return result


def stress(row: dict, frozen: str) -> dict:
    commands = [
        "git ls-files -- '*.py' | head -c 9500",
        "git grep -h '^class ' -- '*.py' | head -c 9500",
        "git grep -h '^def ' -- '*.py' | head -c 9500",
        "printf %s " + base64.b64encode(frozen.encode()).decode() + " | base64 -d | git apply -",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && git diff --no-color HEAD && echo log_after_patch",
        "SUBMIT",
    ]
    outputs = [action(index, cmd) for index, cmd in enumerate(commands)]
    model = DeterministicToolcallModel(outputs=outputs, observation_template=SETTINGS["model"]["observation_template"])
    with sandbox(row) as env:
        controller = agent("member-a", model, env)
        result = controller.run(task=row["problem_statement"])
        checks = [event["submission"] for event in controller.events if "submission" in event]
        if checks != ["rejected", "unchanged"] or result["exit_status"] != "Submitted":
            raise RuntimeError("A malformed submission should be rejected, then corrected")
        submitted = result["submission"]
        if not submitted or submitted != frozen:
            raise RuntimeError("Source did not round-trip unchanged")
        old = admit(env, frozen + "log_after_patch\n", origin="explicit", expected_head=row["base_commit"])
        if old != ("rejected", ""):
            raise RuntimeError("Expected the old terminal path to reject a malformed submission")
        tools = [m for m in controller.messages if m["role"] == "tool"]
        if len(tools) != 5 or any(m["extra"]["returncode"] for m in tools[:4]) or not tools[4]["extra"]["returncode"]:
            raise RuntimeError("Failed shell replay")
        if len(controller.messages) != 14:
            raise RuntimeError("Incomplete replay")
        raw = compact = 0
        for n in range(1, 6):
            messages = controller.messages[: 2 + 2 * n]
            raw += sum(len(m["content"]) for m in messages if m["role"] == "tool")
            compact += sum(len(m["content"]) for m in view(messages) if m["role"] == "tool")
        if raw - compact != sum(e.get("chars_saved", 0) for e in controller.events):
            raise RuntimeError("Context accounting mismatch")
    return {
        "instance_id": row["instance_id"],
        "sha256": sha(frozen.encode()),
        "malformed_rejected": True,
        "explicit_resubmission_identical": True,
        "raw_tool_chars": raw,
        "sent_tool_chars": compact,
    }


def main() -> None:
    logging.disable(logging.CRITICAL)
    rows, evidence = cohort()
    prior = (ROOT / "runs/v10/freeze-dev-01-source/predictions.jsonl").read_bytes()
    if sha(prior) != PRIOR_DRAFTS or len(rows) != 5:
        raise ValueError("Unexpected development cohort or first drafts")
    patches = {p["instance_id"]: p["model_patch"] for p in map(json.loads, prior.splitlines())}
    if patches.keys() != evidence.keys():
        raise ValueError("Expected the same 23 development IDs")
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(stress, row, patches[row["instance_id"]]) for row in rows]
        results = [job.result() for job in jobs]
    raw = sum(x["raw_tool_chars"] for x in results)
    compact = sum(x["sent_tool_chars"] for x in results)
    summary = {
        "split": "dev",
        "time": stamp(),
        "model_calls": 0,
        "historical_drafts": PRIOR_DRAFTS,
        "code": sha(Path(__file__).read_bytes()),
        "late_cases": len(rows),
        "full_cohort": dict(Counter(x["reason"] for x in evidence.values())),
        "mode": "scripted long observations and injected trailing text, testing mechanics only",
        "tool_chars": [raw, compact],
        "cases": results,
    }
    WORK.mkdir(parents=True, exist_ok=True)
    emit(proof(), summary)
    print("First-pass development cohort", summary["full_cohort"])
    print("Exact resubmissions", len(results), "tool chars", raw, compact, "paid calls", 0)


if __name__ == "__main__":
    typer.run(main)
