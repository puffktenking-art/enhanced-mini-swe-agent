"""Score frozen predictions in a separate official SWE-bench process; never generate repairs here."""

import hashlib
import json
import math
import os
import re
import signal
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import typer

DEFAULT_RUNTIME = Path(__file__).resolve().parents[2] / "A7_runtime"
COST_FIELDS = ("cost_usd", "api_calls", "input_tokens", "output_tokens", "generation_seconds")
app = typer.Typer(add_completion=False)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: dict | list) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def load_predictions(path: Path) -> dict[str, dict]:
    records = (
        json.loads(path.read_text())
        if path.suffix == ".json"
        else [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    )
    if isinstance(records, dict):
        if any(not isinstance(record, dict) or record.get("instance_id") != key for key, record in records.items()):
            raise ValueError("Prediction mapping keys must match each record's instance_id")
        records = list(records.values())
    if not isinstance(records, list):
        raise ValueError("Predictions must be a mini benchmark mapping, JSON array, or JSONL records")
    predictions = {}
    for record in records:
        instance = record["instance_id"]
        model = record["model_name_or_path"]
        patch = record["model_patch"]
        if not isinstance(instance, str) or not re.fullmatch(r"[\w.-]+", instance) or instance in (".", ".."):
            raise ValueError("Invalid instance_id")
        if not isinstance(model, str) or not re.fullmatch(r"[\w./:-]+", model) or model in (".", ".."):
            raise ValueError("Invalid model_name_or_path")
        if instance in predictions:
            raise ValueError(f"Duplicate prediction for {instance}; only one frozen candidate per instance is allowed")
        if patch is not None and not isinstance(patch, str):
            raise ValueError(f"model_patch for {instance} must be a string or null")
        predictions[instance] = {
            "instance_id": instance,
            "model_name_or_path": model,
            "model_patch": patch if patch and patch.strip() else "",
        }
    return predictions


def load_costs(path: Path | None) -> dict[str, dict]:
    """Optional JSON mapping instance_id to cost_usd/api_calls/tokens/generation_seconds."""
    costs = json.loads(path.read_text()) if path else {}
    if not isinstance(costs, dict):
        raise ValueError("Costs must map instance_id to per-task measurements")
    for instance, values in costs.items():
        if not isinstance(values, dict):
            raise ValueError(f"Costs for {instance} must be a mapping")
        for field in COST_FIELDS:
            value = values.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0
            ):
                raise ValueError(f"Invalid {field} for {instance}")
    return costs


def collect_results(
    instance_ids: list[str],
    predictions: dict[str, dict],
    report_root: Path,
    aggregate: dict,
    costs: dict[str, dict],
) -> list[dict]:
    """A missing report or infrastructure failure must never become a successful repair."""
    results = []
    for instance in instance_ids:
        prediction = predictions.get(instance)
        report_path = (
            report_root / prediction["model_name_or_path"].replace("/", "__") / instance / "report.json"
            if prediction
            else None
        )
        report = json.loads(report_path.read_text()).get(instance) if report_path and report_path.is_file() else None
        error_ids = set(aggregate.get("error_ids", [])) | set(aggregate.get("infra_failure_ids", []))
        reason = aggregate.get("failure_reasons", {}).get(instance)
        status, resolved, tests_run = "not_run", None, False
        if prediction and not prediction["model_patch"].strip():
            status, resolved = "empty_patch", False
        elif instance in error_ids or (report and report.get("infra_failure")):
            status = "evaluation_error"
        elif report:
            tests_run = any(
                values.get("success") or values.get("failure") for values in report.get("tests_status", {}).values()
            )
            if not isinstance(report.get("resolved"), bool) or (report["resolved"] and not tests_run):
                raise ValueError(f"Incomplete official report for {instance}")
            if report["resolved"] and any(
                report["tests_status"].get(name, {}).get("failure") for name in ("FAIL_TO_PASS", "PASS_TO_PASS")
            ):
                raise ValueError(f"Contradictory official report for {instance}")
            status, resolved = ("resolved" if report["resolved"] else "unresolved"), report["resolved"]
        elif prediction and instance not in aggregate.get("incomplete_ids", []):
            status = "evaluation_error"
        tests_status = report.get("tests_status", {}) if report else {}
        results.append(
            {
                "instance_id": instance,
                "status": status,
                "resolved": resolved,
                "tests_run": tests_run,
                "failure_reason": reason,
                "patch_sha256": hashlib.sha256(prediction["model_patch"].encode()).hexdigest() if prediction else None,
                "official_report": str(report_path) if report_path and report_path.is_file() else None,
                "tests": {
                    name: {
                        "passed": len(tests_status.get(name, {}).get("success", [])),
                        "failed": len(tests_status.get(name, {}).get("failure", [])),
                    }
                    for name in ("FAIL_TO_PASS", "PASS_TO_PASS")
                }
                if tests_status
                else None,
                "cost": {field: costs.get(instance, {}).get(field) for field in COST_FIELDS},
            }
        )
    return results


def summarize(results: list[dict]) -> dict:
    counts = {
        status: sum(row["status"] == status for row in results)
        for status in ("resolved", "unresolved", "empty_patch", "not_run", "evaluation_error")
    }
    cost_totals = {
        field: sum(row["cost"][field] for row in results)
        if results and all(row["cost"][field] is not None for row in results)
        else None
        for field in COST_FIELDS
    }
    return {
        "total_instances": len(results),
        "counts": counts,
        "resolved_rate": counts["resolved"] / len(results) if results else None,
        "cost_totals": cost_totals,
        "cost_per_solved_usd": cost_totals["cost_usd"] / counts["resolved"]
        if cost_totals["cost_usd"] is not None and counts["resolved"]
        else None,
        "cost_known_instances": sum(row["cost"]["cost_usd"] is not None for row in results),
    }


def harness_command(
    runtime: Path,
    dataset: str,
    predictions: Path,
    run_id: str,
    reports: Path,
    instances: list[str],
    timeout: int,
    split: str,
) -> list[str]:
    return [
        str(runtime / ".venv/bin/swebench"),
        "eval",
        dataset,
        "--split",
        split,
        "--predictions",
        str(predictions),
        "--run-id",
        run_id,
        "--workers",
        "1",
        "--timeout",
        str(timeout),
        "--report-dir",
        str(reports),
        *[arg for instance in instances for arg in ("--instance", instance)],
    ]


def harness_environment(
    runtime: Path, inherited: dict[str, str], docker_host: str | None = None, docker_config: Path | None = None
) -> dict[str, str]:
    env = dict(inherited)
    if docker_host is not None:
        env["DOCKER_HOST"] = docker_host
    if docker_config is not None:
        env["DOCKER_CONFIG"] = str(docker_config.resolve())
    env["PATH"] = f"{runtime / '.venv/bin'}:{env.get('PATH', '')}"
    return env


@app.command()
def main(
    predictions: Path = typer.Option(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., help="New scoring directory; existing directories are never overwritten"),
    instance: list[str] = typer.Option(
        None, "--instance", help="Expected task IDs, including tasks with missing predictions"
    ),
    costs: Path | None = typer.Option(None, exists=True, dir_okay=False),
    runtime: Path = typer.Option(DEFAULT_RUNTIME),
    dataset: str | None = typer.Option(None, help="Evaluator-only dataset JSON or Hugging Face dataset ID"),
    split: str = "dev",
    timeout: int = typer.Option(900, min=1),
    harness_timeout: int = typer.Option(1800, min=1),
    docker_host: str | None = typer.Option(None),
    docker_config: Path | None = typer.Option(None),
) -> None:
    """Evaluate frozen mini preds.json, JSON arrays, or standard JSONL using SWE-bench 5.0.2."""
    source, runtime = predictions.resolve(), runtime.resolve()
    frozen_hash = sha256(source)
    records, measurements = load_predictions(source), load_costs(costs)
    instances = sorted(set(instance or records))
    if not instances:
        raise ValueError("Provide predictions or at least one --instance")
    unknown = set(records) - set(instances)
    if unknown:
        raise ValueError(f"Predictions outside the requested task set: {sorted(unknown)}")
    for task_id in instances:
        if not re.fullmatch(r"[\w.-]+", task_id) or task_id in (".", ".."):
            raise ValueError("Invalid --instance")
    output = output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    run_id = "member-a-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    submitted = output / "predictions.jsonl"
    submitted.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records.values()))
    reports = output / "reports"
    reports.mkdir()
    local_dataset = runtime / "data/official_dev_task.json"
    dataset = dataset or (str(local_dataset) if local_dataset.is_file() else "SWE-bench/SWE-bench_Lite")
    dataset = str(Path(dataset).resolve()) if Path(dataset).is_file() else dataset
    command = harness_command(runtime, dataset, submitted, run_id, reports, instances, timeout, split)
    harness_version = (
        subprocess.check_output(
            [
                str(runtime / ".venv/bin/python"),
                "-c",
                "from importlib.metadata import version; print(version('swebench'))",
            ],
            text=True,
        ).strip()
        if records
        else None
    )
    if harness_version and harness_version != "5.0.2":
        raise ValueError(f"This adapter is validated for SWE-bench 5.0.2, found {harness_version}")
    env = harness_environment(runtime, dict(os.environ), docker_host, docker_config)
    started = time.monotonic()
    metadata = {
        "run_id": run_id,
        "command": command,
        "runtime": str(runtime),
        "harness_version": harness_version,
        "dataset": dataset,
        "dataset_sha256": sha256(Path(dataset)) if Path(dataset).is_file() else None,
        "predictions_source": str(source),
        "predictions_source_sha256": frozen_hash,
        "submitted_predictions_sha256": sha256(submitted),
        "expected_instances": instances,
        "docker_host": env.get("DOCKER_HOST"),
        "docker_config": env.get("DOCKER_CONFIG"),
        "generation_during_scoring": False,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    write_json(output / "metadata.json", metadata)
    submitted_hash = sha256(submitted)
    returncode, timed_out = 0, False
    if records:
        with (output / "console.log").open("w") as log:
            process = subprocess.Popen(
                command, cwd=output, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
            )
            try:
                returncode = process.wait(timeout=harness_timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                returncode, timed_out = process.returncode, True
    if sha256(source) != frozen_hash or sha256(submitted) != submitted_hash:
        raise ValueError("Frozen predictions changed during scoring")
    if metadata["dataset_sha256"] and sha256(Path(dataset)) != metadata["dataset_sha256"]:
        raise ValueError("Evaluation dataset changed during scoring")
    report_files = list(reports.glob("*.json"))
    if len(report_files) > 1:
        raise ValueError("Multiple aggregate reports in a fresh evaluation directory")
    aggregate = json.loads(report_files[0].read_text()) if report_files else {}
    rows = collect_results(instances, records, output / "logs/run_evaluation" / run_id, aggregate, measurements)
    for row in rows:
        if row["status"] == "evaluation_error" and not row["failure_reason"]:
            row["failure_reason"] = "harness_timeout" if timed_out else "missing_or_incomplete_report; see console.log"
    result = {
        **summarize(rows),
        "run_id": run_id,
        "harness_returncode": returncode,
        "harness_timed_out": timed_out,
        "evaluation_seconds": round(time.monotonic() - started, 3),
        "console_log": str(output / "console.log") if records else None,
        "official_aggregate_report": str(report_files[0]) if report_files else None,
        "predictions_unchanged": True,
        "results": rows,
    }
    write_json(output / "evaluation_summary.json", result)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    if returncode or timed_out or result["counts"]["evaluation_error"]:
        raise typer.Exit(2)


if __name__ == "__main__":
    app()
