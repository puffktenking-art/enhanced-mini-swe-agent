"""Check frozen inputs against local SWE-bench reports before publishing development counts."""

import json
from decimal import Decimal
from pathlib import Path

import typer

from experiments.v7.audit import sha
from experiments.v7.pilot import ROOT

RUNS = (("v7", "member-a-v7"), ("v8", "member-a-v8"), ("v81", "member-a-v81"))
PUBLIC_SHA = "ab8556ee6cf43dd248b40cfb63f70935f45a26a481ca578e76f685641e262859"
SCORER_SHA = "c404dd5d237f68a3c5423b47c5ab7a69fb09bfbaa61b8acbd25022ff91f0dc45"


def load(path: Path) -> dict:
    return json.loads(path.read_bytes())


def check_history(root: Path = ROOT):
    public = root / "dev-public.json"
    if sha(public) != PUBLIC_SHA:
        raise ValueError("Changed public dev projection")
    cases = {row["instance_id"] for row in load(public)}
    if len(cases) != 23:
        raise ValueError("Expected 23 distinct dev cases")
    previous = {}
    versions = []
    charges = Decimal("0")
    for label, model in RUNS:
        run_id = "a7-" + model + "-01"
        location = root / "runs" / label
        freeze = location / ("freeze-" + model)
        source = freeze / "predictions.jsonl"
        proof = load(freeze / "manifest.json")
        official = root / "scoring" / run_id
        logs = official / "logs/run_evaluation" / run_id
        data = (root / "scoring/v7-official-dev.json") if label == "v7" else official / "frozen-dev.json"
        meta = load(data.with_suffix(".provenance.json"))
        job = load(logs / "run.json")
        if (
            job["split"] != "dev"
            or Path(job["dataset"]).name != data.name
            or meta["split"] != "dev"
            or proof["split"] != "dev"
            or sha(data) != SCORER_SHA
            or meta["dataset_sha256"] != SCORER_SHA
            or meta["image_ids"].keys() != cases
        ):
            raise ValueError("Score was not run on the pinned development input")
        fingerprint = sha(source)
        if (
            fingerprint != meta["frozen_predictions_sha256"]
            or fingerprint != proof["sha256"]
            or fingerprint != (freeze / "predictions.sha256").read_text().strip()
        ):
            raise ValueError("Frozen predictions changed")
        if previous and proof["base_sha256"] != versions[-1]["prediction_sha256"]:
            raise ValueError("Unexpected predecessor")
        agreed = {r["instance_id"]: r["sha256"] for r in proof["cases"]}
        lines = [json.loads(line) for line in source.read_bytes().splitlines()]
        if len(lines) != 23 or cases != {r["instance_id"] for r in lines} or cases != agreed.keys():
            raise ValueError("Missing or duplicated dev prediction")
        by_id = {}
        for row in lines:
            case = row["instance_id"]
            actual = logs / model / case
            frozen = freeze / case / "verification/candidate.patch"
            diff = actual / "patch.diff"
            if (
                not row["model_patch"].strip()
                or row["model_name_or_path"] != model
                or sha(diff) != agreed[case]
                or sha(frozen) != agreed[case]
                or row["model_patch"].encode() != diff.read_bytes()
            ):
                raise ValueError(f"Patch mismatch for {case}")
            report = load(actual / "report.json")[case]
            if not report["tests_status"] or report.get("infra_failure"):
                raise ValueError("Unscored instance")
            counts = {
                group: [len(report["tests_status"][group][key]) for key in ("success", "failure")]
                for group in ("FAIL_TO_PASS", "PASS_TO_PASS")
            }
            if report["resolved"] and any(failed for _, failed in counts.values()):
                raise ValueError("Resolution inconsistent with tests")
            by_id[case] = {"resolved": report["resolved"], "sha256": agreed[case], **counts}
        (aggregate,) = (official / "reports").glob("*.json")
        counts = load(aggregate)
        solved = {c for c in cases if by_id[c]["resolved"] is True}
        if (
            counts["resolved_instances"] != len(solved)
            or set(counts["resolved_ids"]) != solved
            or counts["completed_instances"] != 23
            or counts["total_instances"] != 23
            or counts["submitted_instances"] != 23
            or set(counts["unresolved_ids"]) != cases - solved
            or any(
                counts[k]
                for k in (
                    "error_instances",
                    "empty_patch_instances",
                    "infra_failure_instances",
                    "ambiguous_failure_instances",
                )
            )
        ):
            raise ValueError("Aggregate does not agree with the 23 reports")
        changed = sorted(c for c in cases if previous and previous[c]["sha256"] != agreed[c])
        if previous and any(previous[c]["resolved"] for c in changed):
            raise ValueError("A resolved predecessor changed")
        events = [
            json.loads(line, parse_float=Decimal)
            for log in location.glob("*/*/usage.jsonl")
            for line in log.read_text(encoding="utf8").splitlines()
        ]
        cost = sum((e["cost_usd"] for e in events), start=Decimal(0))
        charges += cost
        if charges > 10 or (label != "v7" and charges * 4_000_000 != proof["cumulative_units"]):
            raise ValueError("Budget reconciliation failed")
        versions.append(
            {
                "version": label,
                "run_id": run_id,
                "resolved": len(solved),
                "unresolved": sorted(cases - solved),
                "prediction_sha256": fingerprint,
                "report_sha256": sha(aggregate),
                "changed": changed,
                "requests": len(events),
                "accounted_usd": str(cost),
                "instances": by_id,
            }
        )
        previous = by_id
    return {"split": "dev", "total": len(cases), "cumulative_usd": str(charges), "versions": versions}


def main(summary: Path | None = None):
    result = check_history()
    print([(v["version"], v["resolved"]) for v in result["versions"]], result["cumulative_usd"])
    if result["versions"][-1]["resolved"] != 23:
        raise typer.Exit(1)
    if summary:
        with summary.open("x", encoding="utf8") as dest:
            json.dump(result, dest, indent=2, sort_keys=True)


if __name__ == "__main__":
    typer.run(main)
