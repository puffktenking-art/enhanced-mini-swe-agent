"""Freeze one complete V11 development batch and score its locked predictions offline."""

import json
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import typer

from experiments.v10.score import (
    DATA_ID,
    HARNESS,
    ROOT,
    Run,
    assemble,
    digest,
    encode,
    freeze_run,
    images_for,
    verify,
)
from experiments.v10.score import summarize as summarize_run
from experiments.v101.score import harness

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
LAUNCHER = harness(HARNESS).encode("utf-8")


@dataclass(frozen=True)
class Batch(Run):
    @property
    def directory(self) -> Path:
        return self.root / "runs/v11"

    @property
    def model(self) -> str:
        return f"member-a-v11-{self.name}"

    @property
    def launcher(self) -> Path:
        return self.directory / f"offline-scorer-{self.name}.sh"

    @property
    def audit(self) -> Path:
        return self.directory / f"{self.name}-audit.json"

    def require_new_score(self) -> None:
        if any(path.exists() or path.is_symlink() for path in (self.official, self.audit, self.launcher)):
            raise FileExistsError("Scoring has already started for this batch")


def summarize(manifest: dict, report: dict) -> dict:
    """Usage covers the V11 increment. Checkpoint suppression reuses the same trajectories."""
    summary = summarize_run(manifest, report)
    summary["incremental_cost_totals"] = summary.pop("cost_totals")
    summary["usage_scope"] = "v11_increment_only"
    summary["same_trajectories_without_checkpoints"]["interpretation"] = "descriptive_only"
    return summary


def _create(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)


def prepare(batch: Batch, manifest: dict, metadata: dict, installed: dict[str, str]) -> dict:
    """Check image identity and stage exact input bytes without launching a process."""
    batch.require_new_score()
    images = images_for(manifest, metadata)
    if installed != images:
        raise ValueError("Verified local development images required")
    current, raw = assemble(batch, batch.frozen)
    if current != manifest or raw != (batch.frozen / "predictions.jsonl").read_bytes():
        raise ValueError("Frozen inputs changed before launch")
    provenance = {
        "run_id": batch.official.name,
        "split": "dev",
        "dataset_sha256": DATA_ID,
        "images": images,
        "predictions_sha256": manifest["sha256"],
        "manifest_sha256": digest(encode(manifest)),
        "launcher_sha256": digest(LAUNCHER),
    }
    batch.official.mkdir(exist_ok=False)
    _create(batch.launcher, LAUNCHER)
    _create(batch.official / "provenance.json", encode(provenance))
    _create(batch.official / "predictions.jsonl", raw)
    return provenance


def command(provenance: dict) -> list[str]:
    return [
        "wsl.exe",
        "-d",
        "Ubuntu-22.04-imported",
        "--exec",
        "bash",
        "-s",
        "--",
        provenance["run_id"],
        provenance["predictions_sha256"],
        DATA_ID,
        digest(encode(provenance)),
    ]


def verify_launch(batch: Batch, manifest: dict, provenance: dict) -> None:
    if (
        verify(batch) != manifest
        or batch.launcher.read_bytes() != LAUNCHER
        or (batch.official / "provenance.json").read_bytes() != encode(provenance)
        or digest((batch.official / "predictions.jsonl").read_bytes()) != manifest["sha256"]
    ):
        raise ValueError("Scoring inputs changed")


@app.command()
def freeze(name: str) -> None:
    """Freeze all 23 development candidates in a new V11 snapshot."""
    batch = Batch(ROOT, name)
    manifest = freeze_run(batch)
    print(batch.frozen, manifest["sha256"], dict(Counter(row["origin"] for row in manifest["cases"])), sep="\n")


@app.command()
def score(name: str) -> None:
    """Evaluate a verified V11 snapshot once with local images and no network."""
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
    summary = summarize(manifest, json.loads(report.read_bytes())) | provenance | {"official_report": str(report)}
    _create(batch.audit, encode(summary))
    print(report, batch.audit, summary["counts"], sep="\n")
    if summary["evaluation_error_ids"]:
        raise typer.Exit(2)


if __name__ == "__main__":
    app()
