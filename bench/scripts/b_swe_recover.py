"""Export a submission already autosaved by SWE-agent after a tool timeout, without replaying any action."""

import hashlib
import json
import re
from pathlib import Path

import typer
from b42_sources import read, sha
from b_budget import USD, Ledger
from b_seal import PROTOCOL
from stage_team import BASELINE_B

UPSTREAM = "3ea751c087f32b16e039a2233dd6eefecef325d5"


def saved_submission(trace: dict, task: dict, usage: dict) -> tuple[bytes, dict]:
    info = trace["info"]
    stats = info["model_stats"]
    calls = usage["requests"].get("charged", 0)
    issue = task["problem_statement"]
    if (
        info.get("swe_agent_hash") != UPSTREAM
        or info.get("exit_status") != "submitted (exit_command_timeout)"
        or not issue.strip()
        or json.dumps(issue, ensure_ascii=False)[1:-1] not in json.dumps(trace["history"], ensure_ascii=False)
        or not isinstance(info.get("submission"), str)
    ):
        raise ValueError("No matching final SWE-agent autosubmission")
    if (
        usage["held_usd"]
        or not 0 < calls == stats["api_calls"] == len(trace["trajectory"]) <= PROTOCOL["step_limit"]
        or stats["tokens_sent"] != usage["input_tokens"]
        or stats["tokens_received"] != usage["output_tokens"]
        or round(stats["instance_cost"] * USD) != round(usage["charged_usd"] * USD)
        or not 0 < usage["charged_usd"] <= PROTOCOL["arm_usd"]
    ):
        raise ValueError("Trajectory and ledger disagree")
    return info["submission"].encode(), {
        "swe_commit": UPSTREAM,
        "version": info["swe_agent_version"],
        "filemap": None,
        "model_stats": stats,
    }


def export(home: Path, key: str, manifest_sha256: str, trajectory_sha256: str) -> None:
    """Recover a terminal record only. Verify the original hashes first and refuse any prior prediction."""
    if not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", key):
        raise ValueError("Invalid public task identifier")
    ident = f"h01/{key}/SWE-agent"
    folder = home / "runs" / "paid" / ident
    target = folder / "prediction.patch"
    output = folder / "result.json"
    manifest, trajectory = folder / "manifest.json", folder / f"{key}.traj"
    if any(p.exists() for p in (target, output, folder / "error.json")):
        raise ValueError("Cannot replace an existing result, candidate or provider incident")
    if sha(manifest) != manifest_sha256 or sha(trajectory) != trajectory_sha256:
        raise ValueError("Run logs do not match the recorded digests")
    header = read(manifest)
    tasks = read(home / "bench" / "holdout01" / "tasks.json")
    (task,) = [row for row in tasks if row["instance_id"] == key]
    expected = PROTOCOL | {
        "group": "h01",
        "arm": "SWE-agent",
        "instance_id": key,
        "split": "holdout01",
        "versions": {"b": BASELINE_B},
        "revision": task["base_commit"],
        "issue_sha256": hashlib.sha256(task["problem_statement"].encode()).hexdigest(),
    }
    if not expected.items() <= header.items() or header["pin"]["digest"] != task["image_id"]:
        raise ValueError("Manifest is not the original Test configuration")
    usage = Ledger(home / "accounting").summary(ident)
    payload, metadata = saved_submission(read(trajectory), task, usage)
    seconds = round(trajectory.stat().st_mtime - manifest.stat().st_mtime, 2)
    if seconds <= 0 or sha(manifest) != manifest_sha256 or sha(trajectory) != trajectory_sha256:
        raise ValueError("Invalid timestamps or changed records")
    count = usage["requests"]["charged"]
    report = header | {
        "exit": "submitted (exit_command_timeout)",
        "elapsed": seconds,
        "calls": count,
        "steps": count,
        "progress": [],
        "usage": usage,
        "patch_sha256": hashlib.sha256(payload).hexdigest(),
        "patch_bytes": len(payload),
        "b42": {},
        "swe": metadata,
        "autosubmission_export": {
            "manifest_sha256": manifest_sha256,
            "trajectory_sha256": trajectory_sha256,
            "elapsed_source": "time from original manifest to saved trajectory (filesystem timestamps)",
        },
    }
    with target.open("xb") as stream:
        stream.write(payload)
    with output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print("Recorded original SWE-agent autosubmission", key, len(payload), "bytes", report["patch_sha256"])


if __name__ == "__main__":
    typer.run(export)
