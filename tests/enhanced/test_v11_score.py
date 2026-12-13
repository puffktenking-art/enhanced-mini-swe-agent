"""Synthetic V11 snapshots, launch arguments and aggregate reports. No scorer execution."""

import ast
import json
from pathlib import Path

import pytest
from typer.main import get_command

from experiments.v10.score import DATA_ID, HARNESS, digest, encode, tag
from experiments.v11.score import LAUNCHER, Batch, app, command, freeze_run, prepare, summarize, verify, verify_launch
from experiments.v101.score import harness


@pytest.fixture
def batch(tmp_path: Path) -> Batch:
    rows = [{"instance_id": f"toy__pkg-{i}", "base_commit": f"{i + 1:040x}"} for i in range(23)]
    public = tmp_path / "dev-public.json"
    public.write_bytes(json.dumps(rows).encode())
    run = Batch(tmp_path, "dev-01", digest(public.read_bytes()))
    run.official.parent.mkdir()
    for i, row in enumerate(rows):
        folder = run.directory / run.name / row["instance_id"]
        folder.mkdir(parents=True)
        origin = ("explicit", "checkpoint", "empty")[i % 3]
        patch = b"" if origin == "empty" else f"@@ -1 +1 @@\r\n-before\r\n+after \u03bb\u2028{i}\r\n".encode()
        result = row | {
            "image": f"sha256:{i + 1:064x}",
            "sha256": digest(patch),
            "origin": origin,
            "exit_status": "Submitted" if origin == "explicit" else "LimitsExceeded",
            "calls": i % 2,
            "cost_usd": (i % 2) * 0.125,
            "seconds": i % 2,
            "earlier_calls": 50,
        }
        (folder / "candidate.patch").write_bytes(patch)
        (folder / "result.json").write_bytes(encode(result))
    return run


def images(manifest: dict) -> tuple[dict, dict]:
    ids = {row["instance_id"]: row["image"] for row in manifest["cases"]}
    return (
        {"split": "dev", "dataset_sha256": DATA_ID, "image_ids": ids},
        {tag(case): image for case, image in ids.items()},
    )


def report_for(manifest: dict) -> dict:
    groups = {
        kind: [r["instance_id"] for r in manifest["cases"] if r["origin"] == kind]
        for kind in ("explicit", "checkpoint", "empty")
    }
    nonempty = groups["explicit"] + groups["checkpoint"]
    solved = groups["explicit"][:2] + groups["checkpoint"][:1]
    report = {"total_instances": 23, "incomplete_ids": []}
    for name, ids in {
        "submitted": nonempty + groups["empty"],
        "completed": nonempty,
        "resolved": solved,
        "unresolved": sorted(set(nonempty) - set(solved)),
        "error": [],
        "infra_failure": [],
        "ambiguous_failure": [],
        "empty_patch": groups["empty"],
    }.items():
        report[f"{name}_ids"] = ids
        report[f"{name}_instances"] = len(ids)
    return report


def test_cli_and_snapshot_do_not_reuse_a_prior_version(batch: Batch):
    assert set(get_command(app).commands) == {"freeze", "score"}
    assert batch.directory == batch.root / "runs/v11"
    assert batch.model == "member-a-v11-dev-01"
    assert batch.official == batch.root / "scoring/a7-member-a-v11-dev-01"
    assert batch.frozen == batch.directory / "freeze-dev-01"
    with pytest.raises(ValueError, match="dev-"):
        Batch(batch.root, "test-01")
    manifest = freeze_run(batch)
    predictions = [json.loads(line) for line in (batch.frozen / "predictions.jsonl").read_bytes().splitlines()]
    assert len(predictions) == 23 and manifest["nonempty"] == 16
    assert {row["model_name_or_path"] for row in predictions} == {batch.model}
    source = batch.directory / batch.name / "toy__pkg-0/candidate.patch"
    assert predictions[0]["model_patch"].encode() == source.read_bytes()
    assert "earlier_calls" not in manifest["cases"][0]
    with pytest.raises(FileExistsError):
        freeze_run(batch)
    source.write_bytes(b"changed after freeze")
    assert verify(batch) == manifest


@pytest.mark.parametrize(
    ("mutation", "message"), [("missing", "directories"), ("extra", "directories"), ("edited", "Inconsistent")]
)
def test_wrong_or_modified_candidates_are_not_frozen(batch: Batch, mutation: str, message: str):
    root = batch.directory / batch.name
    patch = root / "toy__pkg-0/candidate.patch"
    if mutation == "missing":
        patch.unlink()
    elif mutation == "edited":
        patch.write_bytes(b"wrong digest")
    else:
        (root / "extra").mkdir()
        (root / "extra/candidate.patch").write_bytes(b"")
    with pytest.raises(ValueError, match=message):
        freeze_run(batch)
    assert not batch.frozen.exists()


def test_public_projection_is_pinned_and_all_23_unique_cases_are_required(batch: Batch):
    public = batch.root / "dev-public.json"
    rows = json.loads(public.read_bytes())
    public.write_bytes(json.dumps(rows[:-1] + rows[:1]).encode())
    with pytest.raises(ValueError, match="projection"):
        freeze_run(batch)
    with pytest.raises(ValueError, match="23 unique"):
        freeze_run(Batch(batch.root, batch.name, digest(public.read_bytes())))
    assert not batch.frozen.exists()


def test_image_mismatch_or_previous_output_stops_before_staging(batch: Batch):
    manifest = freeze_run(batch)
    meta, installed = images(manifest)
    with pytest.raises(ValueError, match="images"):
        prepare(batch, manifest, meta, installed | {next(iter(installed)): "sha256:" + "a" * 64})
    with pytest.raises(ValueError, match="provenance"):
        prepare(batch, manifest, meta | {"split": "other"}, installed)
    assert not batch.official.exists() and not batch.launcher.exists()
    batch.audit.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        prepare(batch, manifest, meta, installed)
    assert batch.audit.read_bytes() == b"existing" and not batch.official.exists()


def test_offline_launcher_and_input_lock_are_exact(batch: Batch):
    manifest = freeze_run(batch)
    provenance = prepare(batch, manifest, *images(manifest))
    verify_launch(batch, manifest, provenance)
    assert batch.launcher.read_bytes() == LAUNCHER == harness(HARNESS).encode()
    assert provenance["launcher_sha256"] == digest(LAUNCHER)
    assert provenance["manifest_sha256"] == digest(encode(manifest))
    assert (batch.official / "predictions.jsonl").read_bytes() == (batch.frozen / "predictions.jsonl").read_bytes()
    assert command(provenance) == [
        "wsl.exe",
        "-d",
        "Ubuntu-22.04-imported",
        "--exec",
        "bash",
        "-s",
        "--",
        batch.official.name,
        manifest["sha256"],
        DATA_ID,
        digest(encode(provenance)),
    ]
    ast.parse(LAUNCHER.split(b"<<'PY'\n", 1)[1].split(b"\nPY\n", 1)[0])
    assert b'network_mode="none"' in LAUNCHER and b'PIP_NO_INDEX="1"' in LAUNCHER
    with pytest.raises(FileExistsError):
        prepare(batch, manifest, *images(manifest))
    for path in [batch.launcher, batch.official / "provenance.json", batch.official / "predictions.jsonl"]:
        original = path.read_bytes()
        path.write_bytes(b"mutation")
        with pytest.raises(ValueError, match="changed"):
            verify_launch(batch, manifest, provenance)
        path.write_bytes(original)
    (batch.frozen / "toy__pkg-1/candidate.patch").write_bytes(b"mutation")
    with pytest.raises(ValueError, match="Inconsistent"):
        verify_launch(batch, manifest, provenance)


def test_usage_is_incremental_and_the_checkpoint_comparison_is_descriptive(batch: Batch):
    manifest = freeze_run(batch)
    report = report_for(manifest)
    result = summarize(manifest, report)
    assert result["incremental_cost_totals"] == {"calls": 11, "cost_usd": 1.375, "seconds": 11}
    assert result["usage_scope"] == "v11_increment_only"
    assert result["resolved_rate"] == 3 / 23
    comparison = result["same_trajectories_without_checkpoints"]
    assert comparison["resolved"] == 2 and comparison["interpretation"] == "descriptive_only"
    report.update(infra_failure_ids=report["unresolved_ids"][:1], infra_failure_instances=1)
    assert summarize(manifest, report)["resolved_rate"] is None
    report["submitted_instances"] -= 1
    with pytest.raises(ValueError, match="submitted"):
        summarize(manifest, report)
