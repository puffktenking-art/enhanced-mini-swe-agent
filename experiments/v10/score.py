"""Freeze V10 development candidates and evaluate the frozen bytes once, offline."""

import json
import math
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import typer

ROOT = Path(__file__).resolve().parents[3]
DEV_SHA256 = "ab8556ee6cf43dd248b40cfb63f70935f45a26a481ca578e76f685641e262859"
DATA_ID = "c404dd5d237f68a3c5423b47c5ab7a69fb09bfbaa61b8acbd25022ff91f0dc45"
FIELDS = ("instance_id", "base_commit", "image", "sha256", "exit_status", "origin", "calls", "cost_usd", "seconds")
app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)

# Keep the scorer-only dataset opaque. The official CLI may otherwise pull missing images.
HARNESS = """set -eu
source ./runtime.sh
cd "$1"
export DOCKER_HOST=unix:///var/run/docker.sock
check_inputs() {
    test "$(sha256sum predictions.jsonl | cut -d' ' -f1)" = "$2"
    test "$(sha256sum ../v7-official-dev.json | cut -d' ' -f1)" = "$3"
    test "$(sha256sum provenance.json | cut -d' ' -f1)" = "$4"
}
check_inputs "$@"
python -I -B - "$1" <<'PY'
import json
import sys
from importlib.metadata import version
from pathlib import Path

import docker
from docker.models.containers import ContainerCollection
from swebench.cli.cli import app

if version("swebench") != "5.0.2":
    raise RuntimeError("Expected SWE-bench 5.0.2")
images = json.loads(Path("provenance.json").read_bytes())["images"]
client = docker.from_env()
for tag, digest in images.items():
    if client.images.get(tag).id != digest:
        raise RuntimeError("Unexpected local image")
client.close()

def forbidden(*args, **kwargs):
    raise PermissionError("Only existing local images may be used")

create = ContainerCollection.create

def offline_create(self, image, command=None, **kwargs):
    return create(self, images[image], command=command, network_mode="none", **kwargs)

docker.APIClient.pull = docker.APIClient.remove_image = docker.APIClient.prune_images = forbidden
ContainerCollection.create = offline_create
work = Path.cwd()
app(args=["eval", str(work.parent / "v7-official-dev.json"), "--split", "dev",
          "--predictions", str(work / "predictions.jsonl"), "--run-id", sys.argv[1],
          "--workers", "3", "--timeout", "900", "--report-dir", str(work / "reports")],
    prog_name="swebench")
PY
check_inputs "$@"
"""


@dataclass(frozen=True)
class Run:
    root: Path
    name: str
    public_digest: str = DEV_SHA256

    def __post_init__(self) -> None:
        if not re.fullmatch(r"dev-[a-z0-9][a-z0-9-]{0,59}", self.name):
            raise ValueError("Expected a dev-* run name")

    @property
    def directory(self) -> Path:
        return self.root / "runs/v10"

    @property
    def frozen(self) -> Path:
        return self.directory / f"freeze-{self.name}"

    @property
    def model(self) -> str:
        return f"member-a-v10-{self.name}"

    @property
    def official(self) -> Path:
        return self.root / "scoring" / f"a7-{self.model}"


def encode(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode()


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def tag(case: str) -> str:
    return f"a7devfix/sweb.eval.x86_64.{case.lower().replace('__', '_1776_')}:v1-20261212"


def check_record(record: dict, case: str, commit: str, patch: bytes) -> None:
    origin = record["origin"]
    if (
        record["instance_id"] != case
        or record["base_commit"] != commit
        or record["sha256"] != digest(patch)
        or not isinstance(record["image"], str)
        or (record["image"] != tag(case) and not re.fullmatch(r"sha256:[0-9a-f]{64}", record["image"]))
        or origin not in ("explicit", "checkpoint", "empty")
        or (origin == "empty") != (patch == b"")
        or (patch and not patch.decode().strip())
        or not isinstance(record["exit_status"], str)
        or not record["exit_status"].strip()
    ):
        raise ValueError(f"Inconsistent candidate or metadata for {case}")
    if type(record["calls"]) is not int or any(
        type(x) not in (int, float) or not math.isfinite(x) or x < 0
        for x in (record["calls"], record["cost_usd"], record["seconds"])
    ):
        raise ValueError(f"Invalid usage for {case}")


def assemble(run: Run, source: Path) -> tuple[dict, bytes]:
    public = (run.root / "dev-public.json").read_bytes()
    if digest(public) != run.public_digest:
        raise ValueError("Public development projection changed")
    rows = json.loads(public)
    cases = {row["instance_id"]: row["base_commit"] for row in rows}
    if len(rows) != 23 or len(cases) != 23 or source.resolve().parent != run.directory.resolve():
        raise ValueError("Expected 23 unique development IDs in V10")
    if {d.name for d in source.iterdir() if d.is_dir() and (d / "candidate.patch").exists()} != cases.keys():
        raise ValueError("Candidate directories must match the development IDs")
    records, lines = [], []
    for case, commit in cases.items():
        folder = source / case
        if folder.resolve() != folder.absolute() or any(
            (folder / f).is_symlink() for f in ("candidate.patch", "result.json")
        ):
            raise ValueError("Expected local candidate files")
        patch = (folder / "candidate.patch").read_bytes()
        result_bytes = (folder / "result.json").read_bytes()
        result = json.loads(result_bytes)
        record = {key: result[key] for key in FIELDS}
        check_record(record, case, commit, patch)
        record["bytes"] = len(patch)
        if source == run.frozen and result_bytes != encode(record):
            raise ValueError(f"Frozen result changed for {case}")
        records.append(record)
        lines.append(encode({"instance_id": case, "model_name_or_path": run.model, "model_patch": patch.decode()}))
    raw = b"".join(lines)
    return {
        "split": "dev",
        "dataset_sha256": run.public_digest,
        "model_name_or_path": run.model,
        "sha256": digest(raw),
        "nonempty": sum(bool(r["bytes"]) for r in records),
        "cases": records,
    }, raw


def verify(run: Run) -> dict:
    manifest, raw = assemble(run, run.frozen)
    if (
        (run.frozen / "manifest.json").read_bytes() != encode(manifest)
        or (run.frozen / "manifest.sha256").read_text(encoding="ascii").strip() != digest(encode(manifest))
        or (run.frozen / "predictions.jsonl").read_bytes() != raw
        or (run.frozen / "predictions.sha256").read_text(encoding="ascii").strip() != manifest["sha256"]
    ):
        raise ValueError("Frozen development inputs changed")
    return manifest


def freeze_run(run: Run) -> dict:
    manifest, raw = assemble(run, run.directory / run.name)
    run.frozen.mkdir(exist_ok=False)
    for record, line in zip(manifest["cases"], raw.splitlines(), strict=True):
        folder = run.frozen / record["instance_id"]
        folder.mkdir()
        (folder / "candidate.patch").write_bytes(json.loads(line)["model_patch"].encode())
        (folder / "result.json").write_bytes(encode(record))
    for name, content in (("predictions.jsonl", raw), ("manifest.json", encode(manifest))):
        path = run.frozen / name
        path.write_bytes(content)
        path.with_suffix(".sha256").write_bytes((digest(content) + "\n").encode())
    return verify(run)


def images_for(manifest: dict, provenance: dict) -> dict[str, str]:
    ids = provenance["image_ids"]
    if (
        provenance["split"] != "dev"
        or provenance["dataset_sha256"] != DATA_ID
        or ids.keys() != {r["instance_id"] for r in manifest["cases"]}
    ):
        raise ValueError("Unexpected official development provenance")
    for record in manifest["cases"]:
        case = record["instance_id"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", ids[case]) or record["image"] not in (ids[case], tag(case)):
            raise ValueError(f"Image mismatch for {case}")
    return {tag(case): image for case, image in ids.items()}


def summarize(manifest: dict, report: dict) -> dict:
    """Only aggregate IDs are used. Suppressing checkpoints is a fixed-trajectory comparison."""
    records = manifest["cases"]
    cases = {r["instance_id"] for r in records}
    origins = {
        key: {r["instance_id"] for r in records if r["origin"] == key} for key in ("empty", "explicit", "checkpoint")
    }

    def group(key: str) -> set[str]:
        values = report[f"{key}_ids"]
        ids = set(values)
        if not ids <= cases or len(ids) != len(values) or len(ids) != report[f"{key}_instances"]:
            raise ValueError(f"Invalid official {key} records")
        return ids

    solved, failed, errors = group("resolved"), group("unresolved"), group("error")
    infra, ambiguous = group("infra_failure"), group("ambiguous_failure")
    empty = group("empty_patch")
    if (
        report["total_instances"] != len(cases)
        or report["incomplete_ids"]
        or group("submitted") != cases
        or empty != origins["empty"]
        or group("completed") - errors != solved | failed
        or not infra | ambiguous <= failed | errors
        or solved | failed | errors | empty != cases
        or sum(map(len, (solved, failed, errors, empty))) != len(cases)
    ):
        raise ValueError("Official coverage disagrees with frozen predictions")
    unknown = errors | infra
    explicit = solved & origins["explicit"]
    return {
        "total_instances": len(cases),
        "counts": {
            "resolved": len(solved),
            "unresolved": len(failed - unknown),
            "empty_patch": len(empty),
            "evaluation_error": len(unknown),
        },
        "resolved_rate": None if unknown else len(solved) / len(cases),
        "resolved_ids": sorted(solved),
        "evaluation_error_ids": sorted(unknown),
        "ambiguous_failure_ids": sorted(ambiguous),
        "origins": {k: {"submitted": len(v), "resolved": len(solved & v)} for k, v in origins.items()},
        "same_trajectories_without_checkpoints": {
            "resolved": len(explicit),
            "resolved_rate": None if unknown & origins["explicit"] else len(explicit) / len(cases),
            "checkpoint_resolved_ids": sorted(solved - explicit),
        },
        "cost_totals": {k: sum(r[k] for r in records) for k in ("calls", "cost_usd", "seconds")},
    }


@app.command()
def freeze(name: str) -> None:
    """Create a new self-contained snapshot of all 23 development cases."""
    run = Run(ROOT, name)
    manifest = freeze_run(run)
    print(run.frozen, manifest["sha256"], dict(Counter(r["origin"] for r in manifest["cases"])), sep="\n")


@app.command()
def score(name: str) -> None:
    """Run the local official development scorer once for this frozen snapshot."""
    run = Run(ROOT, name)
    manifest = verify(run)
    output = run.directory / f"{name}-audit.json"
    if output.exists() or run.official.exists():
        raise FileExistsError("This run has already been started")
    meta = json.loads((run.official.parent / "v7-official-dev.provenance.json").read_bytes())
    images = images_for(manifest, meta)
    local = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *images], text=True)
    if local.splitlines() != list(images.values()):
        raise ValueError("Verified local development images required")
    provenance = {
        "run_id": run.official.name,
        "split": "dev",
        "dataset_sha256": DATA_ID,
        "images": images,
        "predictions_sha256": manifest["sha256"],
        "manifest_sha256": digest(encode(manifest)),
    }
    run.official.mkdir(exist_ok=False)
    (run.official / "provenance.json").write_bytes(encode(provenance))
    predictions = run.official / "predictions.jsonl"
    predictions.write_bytes((run.frozen / predictions.name).read_bytes())
    with (run.official / "console.log").open("xb") as out:
        subprocess.run(
            [
                "wsl.exe",
                "-d",
                "Ubuntu-22.04-imported",
                "--exec",
                "bash",
                "-s",
                "--",
                run.official.name,
                manifest["sha256"],
                DATA_ID,
                digest(encode(provenance)),
            ],
            cwd=run.official.parent,
            input=HARNESS.encode(),
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
        )
    if verify(run) != manifest or digest(predictions.read_bytes()) != manifest["sha256"]:
        raise ValueError("Prediction mutation during scoring")
    report = run.official / "reports" / f"{run.model}.{run.official.name}.json"
    summary = summarize(manifest, json.loads(report.read_bytes())) | provenance | {"official_report": str(report)}
    with output.open("xb") as stream:
        stream.write(encode(summary))
    print(report, output, summary["counts"], sep="\n")
    if summary["evaluation_error_ids"]:
        raise typer.Exit(2)


if __name__ == "__main__":
    app()
