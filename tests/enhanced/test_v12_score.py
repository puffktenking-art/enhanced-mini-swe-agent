"""Synthetic audited candidates and local SQLite rows. No model or evaluator process."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.main import get_command

from experiments.v10.score import DATA_ID, digest, encode, tag
from experiments.v11 import score as v11
from experiments.v12.score import (
    BATCH_CAP,
    LAUNCHER,
    PRIOR,
    Batch,
    app,
    command,
    freeze_run,
    prepare,
    summarize,
    verify,
    verify_launch,
)


def certify(batch: Batch) -> dict:
    with closing(sqlite3.connect(batch.directory / "total.sqlite")) as db:
        rows = db.execute("SELECT id,instance,phase,reserved,cost FROM requests ORDER BY id").fetchall()
        total = db.execute("SELECT SUM(COALESCE(cost,reserved)) FROM requests").fetchone()[0]
    proof = {
        "split": "dev",
        "plan_sha256": digest((batch.source / "plan.json").read_bytes()),
        "candidates": {
            path.name: {
                "result": digest((path / "result.json").read_bytes()),
                "patch": digest((path / "candidate.patch").read_bytes()),
            }
            for path in batch.source.iterdir()
            if path.is_dir()
        },
        "total_units": total,
        "prior_units": 25_901_571,
        "ledger_sha256": digest(json.dumps(rows, separators=(",", ":")).encode()),
    }
    (batch.source / "verified.json").write_bytes(json.dumps(proof, indent=2).encode())
    return proof


@pytest.fixture
def batch(tmp_path: Path) -> Batch:
    tasks = [{"instance_id": f"demo__repo-{i}", "base_commit": f"{i:040x}"} for i in range(23)]
    public = tmp_path / "dev-public.json"
    public.write_bytes(json.dumps(tasks).encode())
    run = Batch(tmp_path, "dev-01", digest(public.read_bytes()))
    run.source.mkdir(parents=True)
    run.official.parent.mkdir()
    (run.source / "plan.json").write_bytes(encode({"split": "dev", "policy": "synthetic"}))
    with closing(sqlite3.connect(run.directory / "total.sqlite")) as db, db:
        db.execute(
            "CREATE TABLE requests(id INTEGER PRIMARY KEY, instance TEXT, phase TEXT, reserved INTEGER, cost INTEGER)"
        )
        db.execute("INSERT INTO requests VALUES (0,'previous','import',25901571,25901571)")
        for i, task in enumerate(tasks):
            case = task["instance_id"]
            folder = run.source / case
            folder.mkdir()
            patch = b"" if i == 3 else f"@@ -1 +1 @@\r\n-before\r\n+after \u03bb\u2028{i}\r\n".encode()
            reserved, cost = 800, (None if i == 0 else 0 if i == 1 else 200)
            calls = int(i != 3)
            if calls:
                db.execute(
                    "INSERT INTO requests(instance,phase,reserved,cost) VALUES (?,'v12',?,?)", (case, reserved, cost)
                )
            record = task | {
                "image": f"sha256:{i:064x}",
                "origin": "explicit" if patch else "empty",
                "exit_status": "Submitted" if patch else "LimitsExceeded",
                "sha256": digest(patch),
                "calls": calls,
                "cost_usd": calls * (reserved if cost is None else cost) / 4_000_000,
                "seconds": 1.25,
                "previous_calls": 25,
            }
            (folder / "candidate.patch").write_bytes(patch)
            (folder / "result.json").write_bytes(encode(record))
    certify(run)
    return run


def images(manifest: dict) -> tuple[dict, dict]:
    ids = {r["instance_id"]: r["image"] for r in manifest["cases"]}
    return {"split": "dev", "dataset_sha256": DATA_ID, "image_ids": ids}, {tag(k): v for k, v in ids.items()}


def test_snapshot_requires_certificate_and_keeps_v11_launcher(batch: Batch):
    assert set(get_command(app).commands) == {"freeze", "score"}
    assert batch.directory == batch.root / "runs/v12" and batch.official.name == "a7-member-a-v12-dev-01"
    assert batch.frozen == batch.directory / "freeze-dev-01"
    assert (PRIOR, BATCH_CAP) == (25_901_571, 38_781_571)
    ledger = batch.directory / "total.sqlite"
    before = ledger.read_bytes()
    manifest = freeze_run(batch)
    assert manifest == verify(batch) and manifest["nonempty"] == 22
    assert {r["instance_id"] for r in manifest["cases"]} == {f"demo__repo-{i}" for i in range(23)}
    for r in manifest["cases"]:
        name = Path(r["instance_id"]) / "candidate.patch"
        assert (batch.source / name).read_bytes() == (batch.frozen / name).read_bytes()
    prov = prepare(batch, manifest, *images(manifest))
    verify_launch(batch, manifest, prov)
    assert ledger.read_bytes() == before
    assert (batch.official / "verified.json").read_bytes() == (batch.source / "verified.json").read_bytes()
    assert batch.launcher.read_bytes() == v11.LAUNCHER == LAUNCHER
    assert b'network_mode="none"' in LAUNCHER and b'PIP_NO_INDEX="1"' in LAUNCHER
    assert command(prov) == v11.command(prov)
    assert command(prov)[-4:] == [batch.official.name, manifest["sha256"], DATA_ID, digest(encode(prov))]
    with pytest.raises(FileExistsError):
        freeze_run(batch)
    with pytest.raises(FileExistsError):
        prepare(batch, manifest, *images(manifest))


def test_certification_required_even_with_all_candidates(batch: Batch):
    path = batch.source / "verified.json"
    original = path.read_bytes()
    path.unlink()
    with pytest.raises(ValueError, match="verified.json"):
        freeze_run(batch)
    path.write_bytes(b'{"split":"dev",' + original[1:])
    with pytest.raises(ValueError, match="Duplicate"):
        freeze_run(batch)
    assert not batch.frozen.exists()


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("prior_units", 1),
        ("prior_units", float(PRIOR)),
        ("total_units", PRIOR),
        ("total_units", float(PRIOR + 4800)),
        ("split", "other"),
        ("plan_sha256", "wrong"),
        ("ledger_sha256", "wrong"),
        ("candidates", {}),
    ],
)
def test_reject_bad_certificate_before_creating_a_snapshot(batch: Batch, field: str, bad):
    proof = certify(batch)
    assert proof["total_units"] == PRIOR + 4800
    (batch.source / "verified.json").write_bytes(encode(proof | {field: bad}))
    with pytest.raises(ValueError, match="certificate"):
        freeze_run(batch)
    assert not batch.frozen.exists()


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("UPDATE requests SET cost=0 WHERE id=0", "opening"),
        ("UPDATE requests SET phase='v11' WHERE id=1", "unattributed"),
        ("UPDATE requests SET instance='foreign' WHERE id=1", "unattributed"),
        ("UPDATE requests SET cost=801 WHERE id=1", "unattributed"),
        ("UPDATE requests SET cost=-1 WHERE id=1", "unattributed"),
        ("UPDATE requests SET reserved=12880001 WHERE id=1", "ceiling"),
        ("UPDATE requests SET cost=400 WHERE id=1", "incremental"),
        ("UPDATE requests SET instance='demo__repo-5' WHERE id=2", "incremental"),
    ],
)
def test_invalid_ledger_is_rejected_even_with_updated_hashes(batch: Batch, sql: str, message: str):
    with closing(sqlite3.connect(batch.directory / "total.sqlite")) as db, db:
        db.execute(sql)
    certify(batch)
    with pytest.raises(ValueError, match=message):
        freeze_run(batch)
    assert not batch.frozen.exists()


def test_changed_reservation_with_same_total_blocks_launch(batch: Batch):
    manifest = freeze_run(batch)
    with closing(sqlite3.connect(batch.directory / "total.sqlite")) as db, db:
        db.execute("UPDATE requests SET reserved=reserved+1 WHERE id=2")
    with pytest.raises(ValueError, match="certificate"):
        prepare(batch, manifest, *images(manifest))
    assert not batch.official.exists() and not batch.launcher.exists()
    certify(batch)
    with pytest.raises(ValueError, match="snapshot"):
        verify(batch)


def test_new_source_metadata_hidden_from_manifest_cannot_replace_certificate(batch: Batch):
    manifest = freeze_run(batch)
    result = batch.source / "demo__repo-0/result.json"
    result.write_bytes(encode(json.loads(result.read_bytes()) | {"previous_calls": 99}))
    with pytest.raises(ValueError, match="certificate"):
        verify(batch)
    certify(batch)
    with pytest.raises(ValueError, match="snapshot"):
        prepare(batch, manifest, *images(manifest))
    assert not batch.official.exists()


def test_source_and_frozen_bytes_are_checked_at_each_launch(batch: Batch):
    manifest = freeze_run(batch)
    provenance = prepare(batch, manifest, *images(manifest))
    for path in (
        batch.source / "plan.json",
        batch.source / "demo__repo-0/candidate.patch",
        batch.frozen / "demo__repo-1/candidate.patch",
        batch.frozen / "verified.json",
        batch.official / "verified.json",
        batch.official / "predictions.jsonl",
        batch.launcher,
    ):
        original = path.read_bytes()
        path.write_bytes(b"changed")
        with pytest.raises(ValueError):
            verify_launch(batch, manifest, provenance)
        path.write_bytes(original)
    verify_launch(batch, manifest, provenance)


def test_summary_charges_only_this_increment_including_pending_reservations(batch: Batch):
    manifest = freeze_run(batch)
    ids = [r["instance_id"] for r in manifest["cases"]]
    filled = [r["instance_id"] for r in manifest["cases"] if r["origin"] != "empty"]
    report = {"total_instances": 23, "incomplete_ids": []}
    for group, items in {
        "submitted": ids,
        "completed": filled,
        "empty_patch": [ids[3]],
        "resolved": filled[:2],
        "unresolved": filled[2:],
        "infra_failure": [],
        "ambiguous_failure": [],
        "error": [],
    }.items():
        report[group + "_ids"] = items
        report[group + "_instances"] = len(items)
    summary = summarize(manifest, report)
    assert summary["usage_scope"] == "v12_increment_only"
    assert summary["incremental_cost_totals"] == {"calls": 22, "cost_usd": 0.0012, "seconds": 28.75}
    assert summary["resolved_rate"] == 2 / 23 and summary["counts"]["empty_patch"] == 1
