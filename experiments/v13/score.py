"""Verify a sealed pair, then evaluate only the declared development IDs with SWE-bench 5.0.2."""

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import typer

from experiments.v10.sandbox import cases
from experiments.v10.score import DATA_ID, HARNESS, ROOT, digest, encode, images_for, tag
from experiments.v11.score import command
from experiments.v101.score import harness

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
ARMS = ("control", "member-a")


def _launcher() -> bytes:
    base = harness(HARNESS)
    source = 'work.parent / "v7-official-dev.json"'
    anchor = '    test "$(sha256sum provenance.json | cut -d\' \' -f1)" = "$4"'
    if base.count(source) != 1 or base.count(anchor) != 1:
        raise ValueError("Unexpected offline launcher")
    subset = '    test "$(sha256sum subset-dev.json | cut -d\' \' -f1)" = "$5"'
    return base.replace(source, 'work / "subset-dev.json"').replace(anchor, anchor + "\n" + subset).encode()


LAUNCHER = _launcher()


def _unique(items: list[tuple[str, object]]) -> dict:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON field")
    return result


def _read(path: Path) -> bytes:
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError(f"Expected local file {path.name}")
    return path.read_bytes()


def _create(path: Path, data: bytes) -> None:
    with path.open("xb") as f:
        f.write(data)


@dataclass(frozen=True)
class Batch:
    root: Path
    name: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", self.name):
            raise ValueError("Invalid batch name")

    @property
    def directory(self) -> Path:
        return self.root / "runs/v13" / self.name

    def model(self, arm: str) -> str:
        if arm not in ARMS:
            raise ValueError("Expected control or member-a")
        return f"a7-v13-{self.name}-{arm}"

    def official(self, arm: str) -> Path:
        return self.root / "scoring" / self.model(arm)


@dataclass(frozen=True)
class Frozen:
    ids: list[str]
    sha256: str
    predictions: dict[str, bytes]
    empty: dict[str, set[str]]


def read_pair(batch: Batch, available: set[str]) -> Frozen:
    plan_raw = _read(batch.directory / "plan.json")
    plan = json.loads(plan_raw, object_pairs_hook=_unique)
    folder = batch.directory / "frozen"
    marker = _read(folder / "both.json")
    seal = json.loads(marker, object_pairs_hook=_unique)
    ids = seal["ids"]
    when = datetime.fromisoformat(seal["frozen"].replace("Z", "+00:00"))
    if (
        when.utcoffset() != timedelta(0)
        or when > datetime.now(timezone.utc)
        or plan["split"] != "dev"
        or seal["split"] != "dev"
        or seal["plan_sha256"] != digest(plan_raw)
        or not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
        or not set(ids) <= available
        or ids != plan["ids"]
        or set(seal["hashes"]) != set(ARMS)
    ):
        raise ValueError("Expected a sealed development subset matching the plan")
    predictions, empty = {}, {}
    for arm in ARMS:
        raw = _read(folder / arm / "predictions.jsonl")
        if digest(raw) != seal["hashes"][arm]:
            raise ValueError("Frozen predictions changed")
        rows = [json.loads(line, object_pairs_hook=_unique) for line in raw.splitlines()]
        if [row["instance_id"] for row in rows] != ids:
            raise ValueError("Prediction order or coverage changed")
        for row in rows:
            patch = row["model_patch"]
            if (
                set(row) != {"instance_id", "model_name_or_path", "model_patch"}
                or row["model_name_or_path"] != batch.model(arm)
                or not isinstance(patch, str)
                or (patch and not patch.strip())
            ):
                raise ValueError("Invalid sealed prediction")
        predictions[arm] = raw
        empty[arm] = {row["instance_id"] for row in rows if not row["model_patch"]}
    return Frozen(ids, digest(marker), predictions, empty)


def verify(batch: Batch) -> tuple[Frozen, dict[str, dict]]:
    catalog = {row["instance_id"]: row for row in cases(batch.root)}
    return read_pair(batch, set(catalog)), catalog


def subset(raw: bytes, catalog: dict[str, dict], ids: list[str]) -> bytes:
    """Called by the scorer only, after both arms have been verified."""
    rows = json.loads(raw, object_pairs_hook=_unique)
    tasks = {row["instance_id"]: row for row in rows}
    if (
        len(tasks) != len(rows)
        or tasks.keys() != catalog.keys()
        or len(set(ids)) != len(ids)
        or not set(ids) <= tasks.keys()
    ):
        raise ValueError("Invalid official development coverage")
    for case, row in tasks.items():
        if row["base_commit"] != catalog[case]["base_commit"] or row["image"] != tag(case):
            raise ValueError("Unexpected official base or image")
    return json.dumps([tasks[i] for i in ids], allow_nan=False).encode()


def _inputs(batch: Batch, arm: str) -> tuple[Frozen, bytes, dict]:
    folder = batch.official(arm)
    pair, catalog = verify(batch)
    metadata = json.loads(_read(folder.parent / "v7-official-dev.provenance.json"))
    images = images_for({"cases": list(catalog.values())}, metadata)
    raw = _read(folder.parent / "v7-official-dev.json")
    if digest(raw) != DATA_ID:
        raise ValueError("Official development source changed")
    selected = subset(raw, catalog, pair.ids)
    return (
        pair,
        selected,
        {
            "run_id": folder.name,
            "split": "dev",
            "ids": pair.ids,
            "images": {tag(case): images[tag(case)] for case in pair.ids},
            "dataset_sha256": DATA_ID,
            "subset_sha256": digest(selected),
            "predictions_sha256": digest(pair.predictions[arm]),
            "both_sha256": pair.sha256,
            "launcher_sha256": digest(LAUNCHER),
        },
    )


def _check_staged(folder: Path, arm: str, pair: Frozen, selected: bytes, provenance: dict) -> None:
    for name, data in {
        "predictions.jsonl": pair.predictions[arm],
        "subset-dev.json": selected,
        "provenance.json": encode(provenance),
        "offline-scorer.sh": LAUNCHER,
    }.items():
        if _read(folder / name) != data:
            raise ValueError("Staged scoring inputs changed")


def summarize(pair: Frozen, arm: str, report: dict) -> dict:
    ids = set(pair.ids)

    def group(key: str) -> set[str]:
        values = report[key + "_ids"]
        group_ids = set(values)
        if not group_ids <= ids or len(values) != len(group_ids) or len(group_ids) != report[key + "_instances"]:
            raise ValueError(f"Invalid {key} coverage")
        return group_ids

    solved, failed, empty, errors = (group(k) for k in ("resolved", "unresolved", "empty_patch", "error"))
    infra, ambiguous = group("infra_failure"), group("ambiguous_failure")
    if (
        report["total_instances"] != len(ids)
        or report["incomplete_ids"]
        or group("submitted") != ids
        or empty != pair.empty[arm]
        or group("completed") - errors != solved | failed
        or not infra | ambiguous <= failed | errors
        or solved | failed | empty | errors != ids
        or sum(map(len, (solved, failed, empty, errors))) != len(ids)
    ):
        raise ValueError("Official report disagrees with the sealed subset")
    unknown = errors | infra
    return {
        "total_instances": len(ids),
        "counts": {
            "resolved": len(solved),
            "unresolved": len(failed - unknown),
            "empty_patch": len(empty),
            "evaluation_error": len(unknown),
        },
        "resolved_ids": sorted(solved),
        "evaluation_error_ids": sorted(unknown),
        "ambiguous_failure_ids": sorted(ambiguous),
    }


def audit(batch: Batch, arm: str) -> dict:
    folder = batch.official(arm)
    pair, selected, provenance = _inputs(batch, arm)
    _check_staged(folder, arm, pair, selected, provenance)
    report = _read(folder / "reports" / f"{batch.model(arm)}.{folder.name}.json")
    return (
        provenance
        | summarize(pair, arm, json.loads(report, object_pairs_hook=_unique))
        | {
            "report_sha256": digest(report),
        }
    )


@app.command("verify")
def verify_command(name: str) -> None:
    """Check both submissions and the public development manifest without opening scoring data."""
    pair, _ = verify(Batch(ROOT, name))
    print("Verified dev pair", len(pair.ids), pair.sha256)


@app.command()
def score(name: str, arm: str) -> None:
    """Run the offline official evaluator for one arm of a frozen pair, once."""
    batch = Batch(ROOT, name)
    folder = batch.official(arm)
    if folder.exists() or folder.resolve() != folder.absolute():
        raise FileExistsError("Expected a new local scoring directory")
    pair, selected, provenance = _inputs(batch, arm)
    images = provenance["images"]
    local = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *images], text=True)
    if local.splitlines() != list(images.values()):
        raise ValueError("Pinned local images required")
    folder.mkdir(exist_ok=False)
    _create(folder / "predictions.jsonl", pair.predictions[arm])
    _create(folder / "subset-dev.json", selected)
    _create(folder / "provenance.json", encode(provenance))
    _create(folder / "offline-scorer.sh", LAUNCHER)
    _check_staged(folder, arm, pair, selected, provenance)
    if verify(batch)[0] != pair:
        raise ValueError("Frozen pair changed before launch")
    with (folder / "console.log").open("xb") as out:
        subprocess.run(
            [*command(provenance), provenance["subset_sha256"]],
            cwd=folder.parent,
            input=LAUNCHER,
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
        )
    result = audit(batch, arm)
    _create(folder / "audit.json", encode(result))
    print(arm, result["total_instances"], result["counts"], flush=True)
    if result["evaluation_error_ids"]:
        raise typer.Exit(2)


@app.command()
def summary(name: str) -> None:
    """Recheck both audit files and print only paired counts."""
    batch = Batch(ROOT, name)
    pair, _ = verify(batch)
    outcomes = {}
    for arm in ARMS:
        result = audit(batch, arm)
        if result["both_sha256"] != pair.sha256 or _read(batch.official(arm) / "audit.json") != encode(result):
            raise ValueError("Scoring audit changed")
        outcomes[arm] = result
    totals = {arm: result["counts"] for arm, result in outcomes.items()}
    if any(result["evaluation_error_ids"] for result in outcomes.values()):
        print(json.dumps(totals))
        raise typer.Exit(2)
    control, member = (set(outcomes[arm]["resolved_ids"]) for arm in ARMS)
    print(
        json.dumps(
            {
                "n": len(pair.ids),
                "outcomes": totals,
                "both": len(control & member),
                "member_only": len(member - control),
                "control_only": len(control - member),
                "neither": len(set(pair.ids) - control - member),
            }
        )
    )


if __name__ == "__main__":
    app()
