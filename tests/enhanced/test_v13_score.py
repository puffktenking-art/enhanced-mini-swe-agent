"""Synthetic dev-like data only. These tests never invoke Docker, WSL or the evaluator."""

import ast
import json
from pathlib import Path

import pytest
from typer.main import get_command

from experiments.v10.score import DATA_ID, digest, encode, tag
from experiments.v11.score import command
from experiments.v13.score import ARMS, LAUNCHER, Batch, Frozen, _check_staged, app, read_pair, subset, summarize

CATALOG = {
    f"toy__lib-{i}": {"instance_id": f"toy__lib-{i}", "base_commit": f"{i + 1:040x}", "image": f"sha256:{i + 1:064x}"}
    for i in range(23)
}
IDS = ["toy__lib-7", "toy__lib-1", "toy__lib-4"]
PATCH = "diff --git a/code.py b/code.py\n@@ -1 +1 @@\r\n-before\r\n+after \u03bb\u2028\r\n"


@pytest.fixture
def batch(tmp_path: Path) -> Batch:
    run = Batch(tmp_path, "dev-01")
    frozen = run.directory / "frozen"
    frozen.mkdir(parents=True)
    plan = {"split": "dev", "ids": IDS}
    (run.directory / "plan.json").write_bytes(encode(plan))
    hashes = {}
    for arm in ARMS:
        rows = [
            {"instance_id": k, "model_name_or_path": run.model(arm), "model_patch": "" if k == IDS[1] else PATCH}
            for k in IDS
        ]
        data = b"".join(map(encode, rows))
        (frozen / arm).mkdir()
        (frozen / arm / "predictions.jsonl").write_bytes(data)
        hashes[arm] = digest(data)
    seal = plan | {"frozen": "2025-12-01T12:00:00Z", "hashes": hashes, "plan_sha256": digest(encode(plan))}
    (frozen / "both.json").write_bytes(encode(seal))
    return run


def test_cli_and_frozen_noncontiguous_subset(batch: Batch):
    assert set(get_command(app).commands) == {"verify", "score", "summary"}
    pair = read_pair(batch, set(CATALOG))
    assert pair.ids == IDS
    assert pair.empty == {arm: {IDS[1]} for arm in ARMS}
    assert batch.official("member-a") == batch.root / "scoring/a7-v13-dev-01-member-a"
    assert json.loads(pair.predictions["member-a"].splitlines()[0])["model_patch"] == PATCH
    with pytest.raises(ValueError, match="batch"):
        Batch(batch.root, "../bad")
    with pytest.raises(ValueError, match="control"):
        batch.model("../bad")
    with pytest.raises(ValueError, match="subset"):
        read_pair(batch, set(CATALOG) - {IDS[0]})


@pytest.mark.parametrize(
    ("file", "reason"),
    [("control/predictions.jsonl", "changed"), ("member-a/predictions.jsonl", "changed"), ("../plan.json", "subset")],
)
def test_tampering_either_arm_or_plan_stops_before_scoring(batch: Batch, file: str, reason: str):
    p = batch.directory / "frozen" / file
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError, match=reason):
        read_pair(batch, set(CATALOG))
    assert not batch.official("member-a").exists()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("reorder", "order"),
        ("wrong_arm", "Invalid sealed"),
        ("whitespace", "Invalid sealed"),
        ("duplicate", "order"),
        ("duplicate_key", "Duplicate JSON"),
    ],
)
def test_rehashed_invalid_submission_rejected(batch: Batch, change: str, reason: str):
    folder = batch.directory / "frozen"
    p = folder / "control/predictions.jsonl"
    rows = list(map(json.loads, p.read_bytes().splitlines()))
    if change == "reorder":
        rows.reverse()
    elif change == "wrong_arm":
        rows[0]["model_name_or_path"] = batch.model("member-a")
    elif change == "whitespace":
        rows[1]["model_patch"] = " "
    elif change == "duplicate":
        rows[-1] = rows[0]
    data = b"".join(map(encode, rows))
    if change == "duplicate_key":
        data = data.replace(b'{"instance_id":', b'{"instance_id":"extra","instance_id":', 1)
    p.write_bytes(data)
    seal = json.loads((folder / "both.json").read_bytes())
    seal["hashes"]["control"] = digest(data)
    (folder / "both.json").write_bytes(encode(seal))
    with pytest.raises(ValueError, match=reason):
        read_pair(batch, set(CATALOG))


@pytest.mark.parametrize(
    ("key", "value"),
    [("split", "other"), ("frozen", "2025-12-12T12:00:00"), ("frozen", "2100-01-01T00:00:00Z"), ("ids", IDS[:1] * 3)],
)
def test_wrong_split_invalid_time_or_duplicated_ids_even_with_matching_plan(batch: Batch, key: str, value):
    marker = batch.directory / "frozen/both.json"
    plan = batch.directory / "plan.json"
    plan.write_bytes(encode(json.loads(plan.read_bytes()) | {key: value}))
    marker.write_bytes(encode(json.loads(marker.read_bytes()) | {key: value, "plan_sha256": digest(plan.read_bytes())}))
    with pytest.raises(ValueError, match="subset"):
        read_pair(batch, set(CATALOG))


def test_dataset_filter_preserves_only_planned_rows_in_order():
    rows = [v | {"image": tag(k), "opaque": {"text": "\U0001f340"}} for k, v in CATALOG.items()]
    assert json.loads(subset(json.dumps(rows).encode(), CATALOG, IDS)) == [rows[7], rows[1], rows[4]]
    for invalid in (rows[1:], rows + [rows[0]], rows[:-1] + [rows[-1] | {"image": "other"}]):
        with pytest.raises(ValueError):
            subset(json.dumps(invalid).encode(), CATALOG, IDS)


def test_offline_launcher_checks_full_source_and_staged_subset(batch: Batch):
    pair = read_pair(batch, set(CATALOG))
    path = batch.official("control")
    path.mkdir(parents=True)
    selected = b"synthetic-only"
    provenance = {
        "run_id": path.name,
        "predictions_sha256": digest(pair.predictions["control"]),
        "subset_sha256": digest(selected),
    }
    args = [*command(provenance), provenance["subset_sha256"]]
    assert args[-5:] == [
        path.name,
        digest(pair.predictions["control"]),
        DATA_ID,
        digest(encode(provenance)),
        digest(selected),
    ]
    assert b"../v7-official-dev.json" in LAUNCHER and b'work / "subset-dev.json"' in LAUNCHER
    assert b'work.parent / "v7-official-dev.json"' not in LAUNCHER
    assert b'network_mode="none"' in LAUNCHER and b'PIP_NO_INDEX="1"' in LAUNCHER and b"APIClient.pull" in LAUNCHER
    assert b'"$5"' in LAUNCHER and LAUNCHER.count(b'check_inputs "$@"') == 2
    ast.parse(LAUNCHER.split(b"<<'PY'\n", 1)[1].split(b"\nPY\n", 1)[0])
    (path / "predictions.jsonl").write_bytes(pair.predictions["control"])
    (path / "subset-dev.json").write_bytes(selected)
    (path / "provenance.json").write_bytes(encode(provenance))
    (path / "offline-scorer.sh").write_bytes(LAUNCHER)
    _check_staged(path, "control", pair, selected, provenance)
    (path / "subset-dev.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        _check_staged(path, "control", pair, selected, provenance)


def _report(pair: Frozen) -> dict:
    a, b, c = pair.ids
    groups = {
        "submitted": [a, b, c],
        "empty_patch": [b],
        "completed": [a, c],
        "resolved": [a],
        "unresolved": [c],
        "error": [],
        "infra_failure": [],
        "ambiguous_failure": [],
    }
    report = {"total_instances": 3, "incomplete_ids": []}
    for name, ids in groups.items():
        report[name + "_instances"] = len(ids)
        report[name + "_ids"] = ids
    return report


def test_summary_denominator_empty_and_infra_classification(batch: Batch):
    pair = read_pair(batch, set(CATALOG))
    report = _report(pair)
    result = summarize(pair, "control", report)
    assert result["total_instances"] == 3 and result["resolved_ids"] == [IDS[0]]
    assert result["counts"] == {"resolved": 1, "unresolved": 1, "empty_patch": 1, "evaluation_error": 0}
    infra = report | {"infra_failure_instances": 1, "infra_failure_ids": [IDS[2]]}
    assert summarize(pair, "control", infra)["counts"] == {
        "resolved": 1,
        "unresolved": 0,
        "empty_patch": 1,
        "evaluation_error": 1,
    }
    for changed in (
        {"total_instances": 23},
        {"empty_patch_ids": [IDS[2]]},
        {"resolved_ids": ["toy__lib-8"]},
        {"completed_ids": [IDS[0], IDS[0]]},
        {"unresolved_ids": [IDS[0]]},
    ):
        with pytest.raises(ValueError):
            summarize(pair, "control", report | changed)
