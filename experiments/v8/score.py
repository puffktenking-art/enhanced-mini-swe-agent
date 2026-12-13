"""Run the same local SWE-bench dev harness on a new, frozen set of predictions."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PureWindowsPath

import typer

from experiments.v7.audit import audit
from experiments.v7.dev import digest, image_for, load
from experiments.v7.pilot import ROOT
from experiments.v8.flow import history
from experiments.visible_pair import save

SCORER = ROOT / "scoring"
DATA_ID = "c404dd5d237f68a3c5423b47c5ab7a69fb09bfbaa61b8acbd25022ff91f0dc45"


def verify(frozen: Path, name: str):
    rows, _ = history()
    manifest = load(frozen / "manifest.json")
    src = frozen / "predictions.jsonl"
    sha = digest(src.read_bytes())
    if (
        sha != (frozen / "predictions.sha256").read_text().strip()
        or sha != manifest["sha256"]
        or manifest["split"] != "dev"
    ):
        raise ValueError("Freeze mismatch")
    tasks = [json.loads(line) for line in src.read_text(encoding="utf8").splitlines()]
    if len(tasks) != 23 or {r["instance_id"] for r in tasks} != rows.keys():
        raise ValueError("Expected exactly 23 dev tasks")
    agreed = {r["instance_id"]: r["sha256"] for r in manifest["cases"]}
    for record in tasks:
        case = record["instance_id"]
        if record["model_name_or_path"] != name or digest(record["model_patch"].encode()) != agreed[case]:
            raise ValueError("Predictions changed after the manifest")
    return sha


def wsl_path(path: PureWindowsPath) -> str:
    if not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:", path.drive):
        raise ValueError("Expected an absolute Windows drive path")
    return f"/mnt/{path.drive[0].lower()}/{path.relative_to(path.anchor).as_posix()}"


def experiment_dir(experiment: str) -> Path:
    if experiment not in {"v8", "v81"}:
        raise ValueError("Expected v8 or v81")
    return ROOT / "runs" / experiment


def main(name: str, experiment: str = "v8"):
    if not re.fullmatch(r"member-a-v[0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Invalid run identifier")
    directory = experiment_dir(experiment)
    frozen = directory / ("freeze-" + name)
    scoring_root = wsl_path(SCORER.resolve())
    distro = os.getenv("A7_WSL_DISTRO", "").strip()
    launcher = ["wsl.exe", "-d", distro] if distro else ["wsl.exe"]
    sha = verify(frozen, name)
    meta = load(SCORER / "v7-official-dev.provenance.json")
    if meta["split"] != "dev" or meta["dataset_sha256"] != DATA_ID or meta["image_ids"].keys() != history()[0].keys():
        raise ValueError("Unexpected dataset provenance")
    for case, image in meta["image_ids"].items():
        if image_for(case) != image:
            raise ValueError("Incomplete image cache")
    run_id = "a7-" + name + "-01"
    official = SCORER / run_id
    official.mkdir()
    dataset = official / "frozen-dev.json"
    cached = (SCORER / "v7-official-dev.json").read_bytes()
    if hashlib.sha256(cached).hexdigest() != DATA_ID:
        raise ValueError("The verified official dev dataset changed")
    with dataset.open("xb") as out:
        out.write(cached)
    meta["frozen_predictions_sha256"] = sha
    save(official, "frozen-dev.provenance.json", meta)
    cmd = """set -eu
cd "$5"
source ./runtime.sh
cd "$1"
pred="$5/../runs/$4/freeze-$2/predictions.jsonl"
test "$(sha256sum "$pred" | cut -d' ' -f1)" = "$3"
swebench eval "$PWD/frozen-dev.json" --split dev --predictions "$pred" --run-id "$1" --workers 3 --timeout 900 --report-dir "$PWD/reports"
"""
    with (official / "console.log").open("xb") as out:
        subprocess.run(
            [*launcher, "--exec", "bash", "-s", "--", run_id, name, sha, experiment, scoring_root],
            input=cmd.encode(),
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
        )
    if verify(frozen, name) != sha:
        raise ValueError("Prediction mutation")
    audit(frozen, official, dataset, directory / (name + "-audit.json"))


if __name__ == "__main__":
    typer.run(main)
