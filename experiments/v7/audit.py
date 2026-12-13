"""Cross-check official dev reports, signed-off patch bytes, and API reservations."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import typer

from experiments.evaluate import collect_results, load_predictions, summarize


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(frozen: Path, official: Path, dataset: Path, output: Path):
    """Reconcile a completed SWE-bench run with the 23-case frozen file."""
    source = frozen / "predictions.jsonl"
    expected = (frozen / "predictions.sha256").read_text().strip()
    if sha(source) != expected:
        raise ValueError("Frozen predictions changed")
    archive = json.loads((frozen / "manifest.json").read_text())
    metadata = json.loads(dataset.with_suffix(".provenance.json").read_text())
    control = {row["instance_id"]: row for row in archive["cases"]}
    predictions = load_predictions(source)
    if (
        archive["split"] != "dev"
        or metadata["split"] != "dev"
        or metadata["dataset_sha256"] != sha(dataset)
        or expected != archive["sha256"]
        or expected != metadata["frozen_predictions_sha256"]
        or len(predictions) != 23
        or predictions.keys() != control.keys()
        or predictions.keys() != metadata["image_ids"].keys()
    ):
        raise ValueError("Mismatched run inputs")
    (reports,) = (official / "reports").glob("*.json")
    aggregate = json.loads(reports.read_text())
    logs = official / "logs/run_evaluation" / official.name
    run = json.loads((logs / "run.json").read_text())
    if run["split"] != "dev" or Path(run["dataset"]).name != dataset.name:
        raise ValueError("Unexpected scoring source")
    measurements = {}
    for case, prediction in predictions.items():
        patch = logs / prediction["model_name_or_path"] / case / "patch.diff"
        if (
            not patch.is_file()
            or sha(patch) != control[case]["sha256"]
            or patch.read_bytes() != prediction["model_patch"].encode()
        ):
            raise ValueError(f"Missing or changed scorer patch for {case}")
        events = [
            json.loads(line, parse_float=Decimal)
            for path in frozen.parent.glob(f"*/{case}/usage.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        measurements[case] = {
            "api_calls": len(events),
            "cost_usd": float(sum(e["cost_usd"] for e in events)),
            "input_tokens": sum(e.get("input_tokens", 0) for e in events),
            "output_tokens": sum(e.get("output_tokens", 0) for e in events),
            "unconfirmed_calls": sum(e["status"] != "ok" for e in events),
        }
    rows = collect_results(list(predictions), predictions, logs, aggregate, measurements)
    summary = summarize(rows)
    solved = {row["instance_id"] for row in rows if row["resolved"] is True}
    if set(aggregate["resolved_ids"]) != solved or aggregate["resolved_instances"] != len(solved):
        raise ValueError("Aggregate and per-case verdicts disagree")
    for row in rows:
        row["visible"] = control[row["instance_id"]]
    summary.update(
        predictions_sha256=expected,
        dataset_sha256=sha(dataset),
        official_report=str(reports),
        verified_patches=len(rows),
        results=rows,
    )
    with output.open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, indent=2, ensure_ascii=False)
    print(summary["counts"], summary["cost_totals"])


if __name__ == "__main__":
    typer.run(audit)
