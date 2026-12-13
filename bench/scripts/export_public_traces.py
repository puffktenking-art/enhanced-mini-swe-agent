"""Export safe per-message metadata without model text, shell commands, or patches."""

import argparse
import csv
import json
from pathlib import Path

from b42_sources import read


ARMS = ("ABC-Guide", "ABC-Guide-Preview", "BC-Guard")


def text_length(value) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(text_length(part.get("text", "")) for part in value if isinstance(part, dict))
    return 0


def summarize(trajectory: dict) -> list[dict]:
    events = []
    for index, message in enumerate(trajectory.get("messages", []), 1):
        tool_names = [
            call.get("function", {}).get("name", "")
            for call in message.get("tool_calls", [])
            if isinstance(call, dict)
        ]
        events.append(
            {
                "step": index,
                "role": message.get("role", ""),
                "chars": text_length(message.get("content", "")),
                "tools": [name for name in tool_names if name],
            }
        )
    return events


def export(home: Path, scores: Path, output: Path) -> int:
    records = []
    with (scores / "paired.csv").open(encoding="utf-8-sig", newline="") as stream:
        outcomes = {(row["id"], row["arm"]): int(row["resolved"]) for row in csv.DictReader(stream)}
    root = home / "runs" / "paid" / "h01"
    for arm in ARMS:
        for folder in sorted(root.glob(f"*/{arm}"), key=lambda path: path.parent.name):
            outcome = outcomes.get((folder.parent.name, arm))
            if outcome is None:
                continue
            trajectory_file = folder / "trajectory.json"
            if not trajectory_file.is_file():
                continue
            result = read(folder / "result.json") if (folder / "result.json").is_file() else {}
            trace = read(trajectory_file)
            usage = result.get("usage", {})
            records.append(
                {
                    "instance_id": folder.parent.name,
                    "arm": arm,
                    "revision": result.get("revision"),
                    "versions": result.get("versions", {}),
                    "model": result.get("model"),
                    "exit": result.get("exit", trace.get("info", {}).get("exit_status")),
                    "steps": result.get("steps"),
                    "elapsed_seconds": result.get("elapsed"),
                    "calls": result.get("calls"),
                    "input_tokens": usage.get("input_tokens"),
                    "cached_input_tokens": usage.get("cached_tokens"),
                    "output_tokens": usage.get("output_tokens"),
                    "charged_usd": usage.get("charged_usd"),
                    "patch_bytes": result.get("patch_bytes"),
                    "resolved": outcome,
                    "messages": summarize(trace),
                }
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"Exported {len(records)} redacted traces")
    return len(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path, help="Local benchmark data directory")
    parser.add_argument("scores", type=Path, help="Frozen paired report directory")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.home, args.scores, args.output)
