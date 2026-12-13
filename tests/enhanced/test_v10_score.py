"""Synthetic local snapshots and aggregate reports only."""

import ast
import json
from pathlib import Path

import pytest

from experiments.v10.score import DATA_ID, HARNESS, Run, digest, encode, freeze_run, images_for, summarize, tag, verify


@pytest.fixture
def run(tmp_path: Path) -> Run:
    rows = [{"instance_id": f"demo__repo-{i}", "base_commit": f"{i:040x}"} for i in range(23)]
    public = tmp_path / "dev-public.json"
    public.write_bytes(json.dumps(rows).encode())
    experiment = Run(tmp_path, "dev-01", digest(public.read_bytes()))
    for i, row in enumerate(rows):
        case = row["instance_id"]
        folder = experiment.directory / experiment.name / case
        folder.mkdir(parents=True)
        origin = ("explicit", "checkpoint", "empty")[i % 3]
        patch = b"" if origin == "empty" else f"@@ -1 +1 @@\r\n-old\r\n+é\u2028{i}\r\n".encode()
        result = row | {
            "image": tag(case) if i == 0 else f"sha256:{i:064x}",
            "sha256": digest(patch),
            "origin": origin,
            "exit_status": "Submitted" if origin == "explicit" else "LimitsExceeded",
            "calls": 3,
            "cost_usd": 0.125,
            "seconds": 1.5,
            "additional": "not part of the submission",
        }
        (folder / "candidate.patch").write_bytes(patch)
        (folder / "result.json").write_bytes(encode(result))
    return experiment


def report_for(manifest: dict) -> dict:
    ids = [r["instance_id"] for r in manifest["cases"]]
    nonempty = [r["instance_id"] for r in manifest["cases"] if r["origin"] != "empty"]
    groups = {
        "submitted": ids,
        "completed": nonempty,
        "resolved": nonempty[:5],
        "unresolved": nonempty[5:],
        "empty_patch": sorted(set(ids) - set(nonempty)),
        "error": [],
        "infra_failure": [],
        "ambiguous_failure": [],
    }
    report = {"total_instances": 23, "incomplete_ids": []}
    for name, cases in groups.items():
        report[f"{name}_ids"] = cases
        report[f"{name}_instances"] = len(cases)
    return report


def test_freeze_is_byte_exact_independent_and_exclusive(run: Run):
    manifest = freeze_run(run)
    source = run.directory / run.name / "demo__repo-0/candidate.patch"
    rows = [json.loads(line) for line in (run.frozen / "predictions.jsonl").read_bytes().splitlines()]
    assert len(rows) == 23 and manifest["nonempty"] == 16
    assert all(row["model_name_or_path"] == run.model for row in rows)
    assert rows[0]["model_patch"].encode() == source.read_bytes()
    assert rows[2]["model_patch"] == "" and "additional" not in manifest["cases"][0]
    with pytest.raises(FileExistsError):
        freeze_run(run)
    source.write_bytes(b"changed")
    assert verify(run) == manifest
    assert run.official.name == "a7-member-a-v10-dev-01" and run.frozen.name == "freeze-dev-01"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("instance_id", "demo__repo-4"),
        ("base_commit", "other"),
        ("image", "unknown:latest"),
        ("sha256", "changed"),
        ("origin", "empty"),
        ("origin", "other"),
        ("exit_status", ""),
        ("calls", True),
        ("cost_usd", -0.5),
        ("seconds", float("nan")),
    ],
)
def test_inconsistent_metadata_creates_no_partial_snapshot(run: Run, key: str, value):
    path = run.directory / run.name / "demo__repo-0/result.json"
    path.write_bytes(json.dumps(json.loads(path.read_bytes()) | {key: value}).encode())
    with pytest.raises(ValueError):
        freeze_run(run)
    assert not run.frozen.exists()


def test_only_named_dev_runs_are_accepted(tmp_path: Path):
    for wrong in ("../dev-01", "test-01", "dev-01/other", "dev-", "Dev-01"):
        with pytest.raises(ValueError, match="dev-"):
            Run(tmp_path, wrong)


def test_refuse_extra_ids_and_unverified_public_projection(run: Run):
    extra = run.directory / run.name / "unexpected"
    extra.mkdir()
    (extra / "candidate.patch").write_bytes(b"")
    with pytest.raises(ValueError, match="directories"):
        freeze_run(run)
    with pytest.raises(ValueError, match="projection"):
        freeze_run(Run(run.root, run.name))
    assert not run.frozen.exists()


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("manifest.json", b"{}"),
        ("manifest.sha256", b"changed"),
        ("predictions.jsonl", b"{}\n"),
        ("predictions.sha256", b"changed"),
        ("demo__repo-1/candidate.patch", b"changed"),
    ],
)
def test_verify_refuses_changed_snapshot(run: Run, path: str, content: bytes):
    freeze_run(run)
    (run.frozen / path).write_bytes(content)
    with pytest.raises(ValueError):
        verify(run)


def test_frozen_result_cannot_hide_an_edited_byte_count(run: Run):
    freeze_run(run)
    path = run.frozen / "demo__repo-1/result.json"
    path.write_bytes(encode(json.loads(path.read_bytes()) | {"bytes": 0}))
    with pytest.raises(ValueError, match="Frozen result"):
        verify(run)


def test_unsigned_whitespace_and_non_utf8_patches_are_rejected_even_with_matching_digest(run: Run):
    folder = run.directory / run.name / "demo__repo-1"
    path = folder / "result.json"
    for patch in (b" \r\n", b"\xff"):
        (folder / "candidate.patch").write_bytes(patch)
        path.write_bytes(encode(json.loads(path.read_bytes()) | {"sha256": digest(patch)}))
        with pytest.raises(ValueError):
            freeze_run(run)
        assert not run.frozen.exists()


def test_checkpoints_are_removed_only_in_fixed_trajectory_comparison(run: Run):
    manifest = freeze_run(run)
    report = report_for(manifest)
    summary = summarize(manifest, report)
    assert summary["counts"] == {"resolved": 5, "unresolved": 11, "empty_patch": 7, "evaluation_error": 0}
    assert summary["resolved_rate"] == 5 / 23 and summary["origins"]["checkpoint"] == {"submitted": 8, "resolved": 2}
    assert summary["same_trajectories_without_checkpoints"] == {
        "resolved": 3,
        "resolved_rate": 3 / 23,
        "checkpoint_resolved_ids": ["demo__repo-1", "demo__repo-4"],
    }
    assert summary["cost_totals"] == {"calls": 69, "cost_usd": 2.875, "seconds": 34.5}


def test_infrastructure_failures_and_missing_reports_are_not_scored_as_failures(run: Run):
    manifest = freeze_run(run)
    report = report_for(manifest)
    error = report["unresolved_ids"].pop()
    report["unresolved_instances"] -= 1
    report["completed_ids"].remove(error)
    report["completed_instances"] -= 1
    report.update(
        error_ids=[error],
        error_instances=1,
        infra_failure_ids=[report["unresolved_ids"][-1]],
        infra_failure_instances=1,
    )
    summary = summarize(manifest, report)
    assert summary["resolved_rate"] is None and summary["counts"]["evaluation_error"] == 2
    assert summary["counts"]["unresolved"] == 9 and error in summary["evaluation_error_ids"]
    assert summary["same_trajectories_without_checkpoints"]["resolved_rate"] is None


def test_official_coverage_cannot_change(run: Run):
    manifest = freeze_run(run)
    for field in ("submitted", "resolved", "completed", "empty_patch", "unresolved"):
        report = report_for(manifest)
        report[f"{field}_ids"].pop()
        report[f"{field}_instances"] -= 1
        with pytest.raises(ValueError):
            summarize(manifest, report)


def test_expected_local_images_and_offline_launcher(run: Run):
    manifest = freeze_run(run)
    ids = {r["instance_id"]: f"sha256:{i:064x}" for i, r in enumerate(manifest["cases"])}
    meta = {"split": "dev", "dataset_sha256": DATA_ID, "image_ids": ids}
    assert images_for(manifest, meta) == {tag(case): image for case, image in ids.items()}
    for changed in (
        {"split": "test"},
        {"dataset_sha256": "other"},
        {"image_ids": {}},
        {"image_ids": ids | {"demo__repo-1": ids["demo__repo-0"]}},
    ):
        with pytest.raises(ValueError):
            images_for(manifest, meta | changed)
    ast.parse(HARNESS.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0])
    assert '"--split", "dev"' in HARNESS and 'network_mode="none"' in HARNESS
