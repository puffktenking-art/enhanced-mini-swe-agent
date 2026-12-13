"""Freeze and score V12 dev candidates only after the independent audit agrees."""

import json
import sqlite3
import subprocess
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import typer

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v10.score import ROOT, assemble, digest, encode, images_for
from experiments.v11 import score as v11
from experiments.v11.score import LAUNCHER, command

PRIOR = 25_901_571
BATCH_CAP = 38_781_571
app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


@dataclass(frozen=True)
class Batch(v11.Batch):
    @property
    def directory(self) -> Path:
        return self.root / "runs/v12"

    @property
    def model(self) -> str:
        return f"member-a-v12-{self.name}"

    @property
    def source(self) -> Path:
        return self.directory / self.name


def _local(path: Path) -> Path:
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError(f"Expected a local file for {path.name}")
    return path


def _unique(pairs: list[tuple[str, object]]) -> dict:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate audit field")
    return record


def ledger_totals(batch: Batch, records: dict[str, dict]) -> tuple[int, str]:
    path = _local(batch.directory / "total.sqlite")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
        rows = db.execute("SELECT id,instance,phase,reserved,cost FROM requests ORDER BY id").fetchall()
    if not rows or rows[0] != (0, "previous", "import", PRIOR, PRIOR):
        raise ValueError("Wrong V12 opening balance")
    calls, units = Counter(), Counter()
    for i, (request_id, case, phase, reserved, cost) in enumerate(rows[1:]):
        if (
            type(request_id) is not int
            or request_id <= rows[i][0]
            or case not in records
            or phase != "v12"
            or type(reserved) is not int
            or reserved <= 0
            or (cost is not None and (type(cost) is not int or not 0 <= cost <= reserved))
        ):
            raise ValueError("Invalid or unattributed V12 request")
        calls[case] += 1
        units[case] += reserved if cost is None else cost
    total = PRIOR + sum(units.values())
    if total > BATCH_CAP:
        raise ValueError("V12 project ceiling exceeded")
    for case, record in records.items():
        if record["calls"] != calls[case] or Decimal(str(record["cost_usd"])) * UNITS_PER_USD != units[case]:
            raise ValueError(f"V12 incremental usage disagrees for {case}")
    return total, digest(json.dumps(rows, separators=(",", ":")).encode())


def verified_source(batch: Batch) -> tuple[dict, bytes, bytes]:
    proof = _local(batch.source / "verified.json").read_bytes()
    audit = json.loads(proof, object_pairs_hook=_unique)
    manifest, predictions = assemble(batch, batch.source)
    records = {row["instance_id"]: row for row in manifest["cases"]}
    total, ledger_digest = ledger_totals(batch, records)
    expected = {
        "split": "dev",
        "plan_sha256": digest(_local(batch.source / "plan.json").read_bytes()),
        "candidates": {
            case: {"result": digest((batch.source / case / "result.json").read_bytes()), "patch": row["sha256"]}
            for case, row in records.items()
        },
        "total_units": total,
        "prior_units": PRIOR,
        "ledger_sha256": ledger_digest,
    }
    if audit != expected or type(audit["total_units"]) is not int or type(audit["prior_units"]) is not int:
        raise ValueError("V12 audit certificate disagrees with source inputs or ledger")
    return manifest, predictions, proof


def verify(batch: Batch) -> dict:
    manifest, predictions, proof = verified_source(batch)
    if (
        v11.verify(batch) != manifest
        or (batch.frozen / "predictions.jsonl").read_bytes() != predictions
        or _local(batch.frozen / "verified.json").read_bytes() != proof
    ):
        raise ValueError("V12 source and frozen snapshot disagree")
    return manifest


def freeze_run(batch: Batch) -> dict:
    manifest, predictions, proof = verified_source(batch)
    if v11.freeze_run(batch) != manifest or (batch.frozen / "predictions.jsonl").read_bytes() != predictions:
        raise ValueError("Candidates changed during freeze")
    v11._create(batch.frozen / "verified.json", proof)
    return verify(batch)


def prepare(batch: Batch, manifest: dict, metadata: dict, installed: dict[str, str]) -> dict:
    if verify(batch) != manifest:
        raise ValueError("Changed frozen manifest")
    provenance = v11.prepare(batch, manifest, metadata, installed)
    v11._create(batch.official / "verified.json", (batch.frozen / "verified.json").read_bytes())
    return provenance


def verify_launch(batch: Batch, manifest: dict, provenance: dict) -> None:
    v11.verify_launch(batch, manifest, provenance)
    if verify(batch) != manifest or (
        _local(batch.official / "verified.json").read_bytes() != (batch.frozen / "verified.json").read_bytes()
    ):
        raise ValueError("V12 audit changed during scoring")


def summarize(manifest: dict, report: dict) -> dict:
    summary = v11.summarize(manifest, report)
    summary["usage_scope"] = "v12_increment_only"
    summary["incremental_cost_totals"]["cost_usd"] = float(sum(Decimal(str(r["cost_usd"])) for r in manifest["cases"]))
    return summary


@app.command()
def freeze(name: str) -> None:
    """Freeze an audited V12 development batch into a new directory."""
    batch = Batch(ROOT, name)
    manifest = freeze_run(batch)
    print(batch.frozen, manifest["sha256"], dict(Counter(row["origin"] for row in manifest["cases"])), sep="\n")


@app.command()
def score(name: str) -> None:
    """Run the same offline official harness as V11, once per verified snapshot."""
    batch = Batch(ROOT, name)
    batch.require_new_score()
    manifest = verify(batch)
    metadata = json.loads((batch.official.parent / "v7-official-dev.provenance.json").read_bytes())
    tags = images_for(manifest, metadata)
    ids = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *tags], text=True)
    provenance = prepare(batch, manifest, metadata, dict(zip(tags, ids.splitlines(), strict=True)))
    verify_launch(batch, manifest, provenance)
    with (batch.official / "console.log").open("xb") as out:
        subprocess.run(
            command(provenance),
            cwd=batch.official.parent,
            input=LAUNCHER,
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
        )
    verify_launch(batch, manifest, provenance)
    report = batch.official / "reports" / f"{batch.model}.{batch.official.name}.json"
    summary = (
        summarize(manifest, json.loads(report.read_bytes()))
        | provenance
        | {
            "official_report": str(report),
            "verified_sha256": digest((batch.official / "verified.json").read_bytes()),
        }
    )
    v11._create(batch.audit, encode(summary))
    print(report, batch.audit, summary["counts"], sep="\n")
    if summary["evaluation_error_ids"]:
        raise typer.Exit(2)


if __name__ == "__main__":
    app()
