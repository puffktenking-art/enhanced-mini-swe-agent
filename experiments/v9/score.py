"""Verify and score an immutable V9 dev run independently of generation and selection."""

import json
import re
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import typer

from experiments.evaluate import collect_results, summarize
from experiments.v9.drafts import DEV_SHA256, ROOT

DATA_ID = "c404dd5d237f68a3c5423b47c5ab7a69fb09bfbaa61b8acbd25022ff91f0dc45"
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
HARNESS = """set -eu
source ./runtime.sh
cd "$1"
test "$(python -c 'from importlib.metadata import version; print(version("swebench"))')" = 5.0.2
test "$(sha256sum predictions.jsonl | cut -d' ' -f1)" = "$2"
test "$(sha256sum frozen-dev.json | cut -d' ' -f1)" = "$3"
swebench eval "$PWD/frozen-dev.json" --split dev --predictions "$PWD/predictions.jsonl" --run-id "$1" --workers 3 --timeout 900 --report-dir "$PWD/reports"
"""


@dataclass(frozen=True)
class Frozen:
    model: str
    predictions: dict[str, dict]
    digest: str
    manifest_digest: str

    @property
    def run_id(self) -> str:
        return f"a7-{self.model}-01"


def save(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def index(rows: list[dict]) -> dict[str, dict]:
    records = {row["instance_id"]: row for row in rows}
    if len(rows) != 23 or len(records) != 23:
        raise ValueError("Expected exactly 23 unique development instances")
    return records


def verify(frozen: Path, public: Path, public_digest: str = DEV_SHA256) -> Frozen:
    projection = public.read_bytes()
    if sha256(projection).hexdigest() != public_digest:
        raise ValueError("Public dev projection changed")
    cases = index(json.loads(projection))
    raw = (frozen / "predictions.jsonl").read_bytes()
    digest = sha256(raw).hexdigest()
    manifest = (frozen / "manifest.json").read_bytes()
    meta = json.loads(manifest)
    if (
        meta["split"] != "dev"
        or meta.get("dataset_sha256", public_digest) != public_digest
        or meta["sha256"] != digest
        or (frozen / "predictions.sha256").read_text(encoding="ascii").strip() != digest
    ):
        raise ValueError("Frozen dev metadata mismatch")
    control = index(meta["cases"])
    predictions = index([json.loads(line) for line in raw.splitlines()])
    model = meta.get("model_name_or_path", next(iter(predictions.values()))["model_name_or_path"])
    if not NAME.fullmatch(model) or not cases.keys() == predictions.keys() == control.keys():
        raise ValueError("Invalid model name or development ids")
    for case, record in predictions.items():
        patch = record["model_patch"]
        if not isinstance(patch, str) or (patch and not patch.strip()):
            raise ValueError(f"Invalid submission for {case}")
        data = patch.encode()
        entry = control[case]
        candidate = frozen / case / "candidate.patch"
        if (
            record["model_name_or_path"] != model
            or entry["sha256"] != sha256(data).hexdigest()
            or entry.get("bytes", len(data)) != len(data)
            or entry.get("base_commit", cases[case]["base_commit"]) != cases[case]["base_commit"]
            or (candidate.exists() and candidate.read_bytes() != data)
        ):
            raise ValueError(f"Changed patch or metadata for {case}")
    nonempty = sum(bool(record["model_patch"]) for record in predictions.values())
    if meta.get("nonempty", nonempty) != nonempty:
        raise ValueError("Nonempty count mismatch")
    return Frozen(model, predictions, digest, sha256(manifest).hexdigest())


def prepare(scorer: Path, run: Frozen, frozen: Path) -> Path:
    data = (scorer / "v7-official-dev.json").read_bytes()
    meta = json.loads((scorer / "v7-official-dev.provenance.json").read_bytes())
    if sha256(data).hexdigest() != DATA_ID or meta["dataset_sha256"] != DATA_ID or meta["split"] != "dev":
        raise ValueError("Unverified cached dev dataset")
    tasks = index(json.loads(data))
    if not tasks.keys() == meta["image_ids"].keys() == run.predictions.keys():
        raise ValueError("Scoring ids do not match frozen dev predictions")
    images = [task["image"] for task in tasks.values()]
    local = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *images], text=True)
    if local.splitlines() != [meta["image_ids"][case] for case in tasks]:
        raise ValueError("Unexpected local image cache")
    official = scorer / run.run_id
    official.mkdir(exist_ok=False)
    (official / "frozen-dev.json").write_bytes(data)
    (official / "predictions.jsonl").write_bytes((frozen / "predictions.jsonl").read_bytes())
    save(official / "frozen-dev.provenance.json", meta | {"frozen_predictions_sha256": run.digest})
    return official


def audit(run: Frozen, official: Path, output: Path, data_digest: str = DATA_ID) -> dict:
    dataset = official / "frozen-dev.json"
    meta = json.loads((official / "frozen-dev.provenance.json").read_bytes())
    logs = official / "logs/run_evaluation" / run.run_id
    origin = json.loads((logs / "run.json").read_bytes())
    if (
        official.name != run.run_id
        or meta["split"] != "dev"
        or origin["split"] != "dev"
        or Path(origin["dataset"]).parts[-2:] != (run.run_id, dataset.name)
        or meta["image_ids"].keys() != run.predictions.keys()
        or meta["dataset_sha256"] != data_digest
        or sha256(dataset.read_bytes()).hexdigest() != data_digest
        or meta["frozen_predictions_sha256"] != run.digest
        or sha256((official / "predictions.jsonl").read_bytes()).hexdigest() != run.digest
    ):
        raise ValueError("Scorer inputs or run metadata changed")

    report = official / "reports" / f"{run.model}.{run.run_id}.json"
    aggregate = json.loads(report.read_bytes())
    ids = set(run.predictions)
    empty = {case for case, record in run.predictions.items() if not record["model_patch"]}
    if aggregate["total_instances"] != len(ids) or aggregate["incomplete_ids"]:
        raise ValueError("Incomplete official development split")
    for field, expected in (("submitted", ids), ("empty_patch", empty)):
        if sorted(aggregate[f"{field}_ids"]) != sorted(expected) or aggregate[f"{field}_instances"] != len(expected):
            raise ValueError(f"Official {field} records disagree with the frozen inputs")

    rows = collect_results(list(run.predictions), run.predictions, logs, aggregate, {})
    for row in rows:
        case = row["instance_id"]
        patch = logs / run.model / case / "patch.diff"
        expected = run.predictions[case]["model_patch"].encode()
        if case in empty:
            if patch.exists() or row["official_report"]:
                raise ValueError(f"Unexpected scorer artifacts for empty submission {case}")
        elif not patch.is_file() or patch.read_bytes() != expected:
            raise ValueError(f"Missing or changed scorer patch for {case}")
        row.update(
            patch_bytes=len(expected),
            scorer_patch=str(patch) if expected else None,
            scorer_patch_sha256=sha256(patch.read_bytes()).hexdigest() if expected else None,
        )
    resolved = {row["instance_id"] for row in rows if row["resolved"] is True}
    if sorted(aggregate["resolved_ids"]) != sorted(resolved) or aggregate["resolved_instances"] != len(resolved):
        raise ValueError("Official aggregate and per-case verdicts disagree")
    summary = summarize(rows) | {
        "run_id": run.run_id,
        "split": "dev",
        "model_name_or_path": run.model,
        "predictions_sha256": run.digest,
        "manifest_sha256": run.manifest_digest,
        "dataset_sha256": data_digest,
        "official_report": str(report),
        "verified_patches": len(ids - empty),
        "empty_patch_ids": sorted(empty),
        "results": rows,
    }
    save(output, summary)
    return summary


def main(name: str) -> None:
    if not NAME.fullmatch(name):
        raise ValueError("Invalid frozen directory name")
    root = ROOT / "runs/v9"
    frozen = root / name
    public = ROOT / "dev-public.json"
    output = root / f"{name}-audit.json"
    if output.exists() or frozen.resolve().parent != root.resolve():
        raise ValueError("Audit already exists or run directory is outside V9")
    run = verify(frozen, public)
    official = prepare(ROOT / "scoring", run, frozen)
    with (official / "console.log").open("xb") as stream:
        subprocess.run(
            ["wsl.exe", "-d", "Ubuntu-22.04-imported", "--exec", "bash", "-s", "--", run.run_id, run.digest, DATA_ID],
            cwd=official.parent,
            input=HARNESS.encode(),
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=True,
        )
    if run != verify(frozen, public):
        raise ValueError("Frozen inputs changed during evaluation")
    summary = audit(run, official, output)
    print(summary["official_report"], output, summary["counts"], sep="\n")


if __name__ == "__main__":
    typer.run(main)
