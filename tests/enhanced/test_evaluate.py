import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.evaluate import (
    collect_results,
    harness_command,
    harness_environment,
    load_costs,
    load_predictions,
    summarize,
)


def prediction(instance: str, patch: str = "diff --git a/a b/a\n") -> dict:
    return {"instance_id": instance, "model_name_or_path": "organization/model", "model_patch": patch}


def official_report(root: Path, instance: str, resolved: bool, infra_failure: bool = False) -> None:
    directory = root / "organization__model" / instance
    directory.mkdir(parents=True)
    (directory / "report.json").write_text(
        json.dumps(
            {
                instance: {
                    "resolved": resolved,
                    "infra_failure": infra_failure,
                    "tests_status": {
                        "FAIL_TO_PASS": {
                            "success": ["fix"] if resolved else [],
                            "failure": [] if resolved else ["fix"],
                        },
                        "PASS_TO_PASS": {"success": ["regression"], "failure": []},
                    },
                }
            }
        )
    )


def test_distinguishes_success_failure_empty_missing_and_environment_error(tmp_path):
    for instance, resolved, infra_failure in [
        ("success", True, False),
        ("failure", False, False),
        ("infra", False, True),
    ]:
        official_report(tmp_path, instance, resolved, infra_failure)
    records = {instance: prediction(instance) for instance in ("success", "failure", "infra", "absent_report")}
    records["empty"] = prediction("empty", "")
    rows = collect_results(list(records) + ["missing"], records, tmp_path, {}, {"success": {"cost_usd": 0.5}})
    assert {row["instance_id"]: row["status"] for row in rows} == {
        "success": "resolved",
        "failure": "unresolved",
        "infra": "evaluation_error",
        "absent_report": "evaluation_error",
        "empty": "empty_patch",
        "missing": "not_run",
    }
    assert rows[0]["tests"] == {"FAIL_TO_PASS": {"passed": 1, "failed": 0}, "PASS_TO_PASS": {"passed": 1, "failed": 0}}
    assert rows[1]["resolved"] is False and rows[1]["tests_run"] is True
    assert rows[2]["resolved"] is None and rows[-1]["tests_run"] is False
    assert summarize(rows)["resolved_rate"] == 1 / 6
    assert summarize(rows)["cost_totals"]["cost_usd"] is None
    assert summarize(rows)["cost_known_instances"] == 1


def test_summary_cannot_override_missing_or_infrastructure_report(tmp_path):
    official_report(tmp_path, "broken", True)
    rows = collect_results(
        ["broken", "missing"],
        {key: prediction(key) for key in ("broken", "missing")},
        tmp_path,
        {
            "infra_failure_ids": ["broken"],
            "resolved_ids": ["broken", "missing"],
            "failure_reasons": {"broken": "missing_dependency"},
        },
        {},
    )
    assert [row["status"] for row in rows] == ["evaluation_error", "evaluation_error"]
    assert rows[0]["failure_reason"] == "missing_dependency"
    assert summarize(rows)["counts"]["resolved"] == 0


def test_rejects_success_with_failed_or_unexecuted_tests(tmp_path):
    official_report(tmp_path, "task", False)
    path = tmp_path / "organization__model/task/report.json"
    report = json.loads(path.read_text())
    report["task"]["resolved"] = True
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Contradictory"):
        collect_results(["task"], {"task": prediction("task")}, tmp_path, {}, {})
    report["task"]["tests_status"] = {"FAIL_TO_PASS": {"success": [], "failure": []}}
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Incomplete"):
        collect_results(["task"], {"task": prediction("task")}, tmp_path, {}, {})


def test_load_standard_predictions_preserves_patch_and_rejects_multiple_candidates(tmp_path):
    path = tmp_path / "predictions.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(prediction(instance, patch))
            for instance, patch in [("real", "exact\npatch\n"), ("empty", "  \n"), ("null", None)]
        )
    )
    assert load_predictions(path)["real"]["model_patch"] == "exact\npatch\n"
    assert load_predictions(path)["empty"]["model_patch"] == load_predictions(path)["null"]["model_patch"] == ""
    path.write_text(json.dumps(prediction("duplicate")) + "\n" + json.dumps(prediction("duplicate")))
    with pytest.raises(ValueError, match="Duplicate"):
        load_predictions(path)


def test_loads_mini_benchmark_mapping_and_converts_to_standard_records(tmp_path):
    path = tmp_path / "preds.json"
    path.write_text(json.dumps({"real": prediction("real", "exact\npatch\n"), "empty": prediction("empty", None)}))
    converted = tmp_path / "predictions.jsonl"
    converted.write_text("".join(json.dumps(record) + "\n" for record in load_predictions(path).values()))
    assert load_predictions(converted) == {
        "real": prediction("real", "exact\npatch\n"),
        "empty": prediction("empty", ""),
    }
    path.write_text(json.dumps({"alias": prediction("different")}))
    with pytest.raises(ValueError, match="mapping keys"):
        load_predictions(path)


@pytest.mark.parametrize(
    ("field", "value"), [("instance_id", "../escape"), ("model_name_or_path", ".."), ("model_patch", 3)]
)
def test_rejects_unsafe_or_invalid_prediction_fields(tmp_path, field, value):
    path = tmp_path / "predictions.json"
    path.write_text(json.dumps([{**prediction("task"), field: value}]))
    with pytest.raises(ValueError):
        load_predictions(path)


def test_costs_keep_unknowns_and_do_not_invent_free_runs(tmp_path):
    path = tmp_path / "costs.json"
    path.write_text(json.dumps({"task": {"cost_usd": 0, "api_calls": 2}}))
    rows = collect_results(["task"], {"task": prediction("task", "")}, tmp_path, {}, load_costs(path))
    assert summarize(rows)["cost_totals"]["cost_usd"] == 0
    assert summarize(rows)["cost_totals"]["api_calls"] == 2
    assert summarize(rows)["cost_totals"]["input_tokens"] is None
    path.write_text(json.dumps({"task": {"cost_usd": -0.1}}))
    with pytest.raises(ValueError, match="Invalid cost_usd"):
        load_costs(path)


def test_cost_per_solved_includes_failed_attempts_and_requires_complete_costs(tmp_path):
    official_report(tmp_path, "success", True)
    official_report(tmp_path, "failure", False)
    records = {key: prediction(key) for key in ("success", "failure")}
    rows = collect_results(
        list(records), records, tmp_path, {}, {"success": {"cost_usd": 0.25}, "failure": {"cost_usd": 0.75}}
    )
    assert summarize(rows)["cost_per_solved_usd"] == 1.0
    assert summarize(rows[1:])["cost_per_solved_usd"] is None
    rows[1]["cost"]["cost_usd"] = None
    assert summarize(rows)["cost_per_solved_usd"] is None


def test_docker_environment_preserves_native_defaults_and_explicit_overrides(tmp_path):
    native = {"PATH": "/usr/bin", "OTHER": "unchanged"}
    assert harness_environment(tmp_path, native) == {
        "PATH": f"{tmp_path / '.venv/bin'}:/usr/bin",
        "OTHER": "unchanged",
    }
    inherited = {**native, "DOCKER_HOST": "unix:///run/user/1000/docker.sock", "DOCKER_CONFIG": "/server/config"}
    assert harness_environment(tmp_path, inherited)["DOCKER_HOST"] == "unix:///run/user/1000/docker.sock"
    assert harness_environment(tmp_path, inherited)["DOCKER_CONFIG"] == "/server/config"
    assert harness_environment(tmp_path, inherited, "tcp://server:2376", tmp_path)["DOCKER_HOST"] == "tcp://server:2376"
    assert harness_environment(tmp_path, inherited, docker_config=tmp_path)["DOCKER_CONFIG"] == str(tmp_path)
    assert native == {"PATH": "/usr/bin", "OTHER": "unchanged"}


def test_harness_command_uses_single_worker_and_separate_frozen_predictions(tmp_path):
    command = harness_command(
        tmp_path,
        "/private/evaluator/task.json",
        tmp_path / "predictions.jsonl",
        "fresh-run",
        tmp_path / "reports",
        ["one", "two"],
        123,
        "dev",
    )
    assert command[:3] == [str(tmp_path / ".venv/bin/swebench"), "eval", "/private/evaluator/task.json"]
    assert command[command.index("--workers") + 1] == "1"
    assert command[-4:] == ["--instance", "one", "--instance", "two"]
    assert command[command.index("--timeout") + 1] == "123"
    assert "--gold" not in command


def test_missing_prediction_cli_records_not_run_without_starting_harness(tmp_path):
    predictions = tmp_path / "preds.json"
    predictions.write_text("{}")
    output = tmp_path / "evaluation"
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[2] / "experiments/evaluate.py"),
            "--predictions",
            str(predictions),
            "--output-dir",
            str(output),
            "--instance",
            "missing",
            "--runtime",
            str(tmp_path / "missing-runtime"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads((output / "evaluation_summary.json").read_text())["counts"]["not_run"] == 1
    assert json.loads((output / "evaluation_summary.json").read_text())["results"][0]["resolved"] is None
    assert predictions.read_text() == "{}"
    assert (output / "predictions.jsonl").read_text() == ""
    repeated = subprocess.run(result.args, capture_output=True, text=True, timeout=15)
    assert repeated.returncode != 0 and "FileExistsError" in repeated.stderr
