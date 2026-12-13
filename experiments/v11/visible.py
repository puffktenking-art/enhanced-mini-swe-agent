"""Pair immutable V10 development drafts with clean, offline repository observations."""

import json
import logging
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import typer

from experiments.v9.repository import run_targets, select_targets
from experiments.v10.sandbox import cases, sandbox
from experiments.v10.score import Run, verify
from minisweagent.enhanced.v10.checkpoint import validate_submission

ROOT = Path(__file__).resolve().parents[3]
SOURCE = "4f1a198479042f021e235abfb36bd2e5b7226156952d631bfa4406253faacde9"
STATUSES = {"passed", "failed", "error", "skipped"}


def _write(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)


def _check(targets: list[str], results: dict[str, str]) -> None:
    if list(results) != targets or len(set(targets)) != len(targets) or not set(results.values()) <= STATUSES:
        raise ValueError("Inconsistent visible test results")


def measure(row: dict, patch: str, targets: list[str], out: Path) -> dict[str, str]:
    """Use an empty patch for HEAD. Never reuse a container or replace its evidence."""
    if any((out / name).exists() for name in ("pytest.log", "repository.json")):
        raise FileExistsError("Existing visible repository evidence")
    with sandbox(row) as env:
        if patch:
            if not validate_submission(env, patch, expected_head=row["base_commit"]):
                raise ValueError("Rejected non-source or invalid candidate")
            subprocess.run(
                ["docker", "exec", "-i", "-w", "/testbed", env.container_id, "git", "apply", "--index", "-"],
                input=patch.encode(),
                check=True,
                capture_output=True,
                timeout=20,
            )
        results = run_targets(env, targets, out)
    _check(targets, results)
    return results


def _side(row: dict, patch: str, targets: list[str], directory: Path, label: str) -> dict[str, str]:
    """Retain interrupted attempts. A completed side is bound to the exact files and inputs."""
    receipt = directory / f"{label}.json"
    fingerprint = sha256(json.dumps([row["image"], row["base_commit"], patch, targets]).encode()).hexdigest()
    if receipt.exists():
        record = json.loads(receipt.read_bytes())
        if not re.fullmatch(label + r"(?:-[0-9]+)?", record["folder"]) or record["input"] != fingerprint:
            raise ValueError("Changed visible replay inputs")
        out = directory / record["folder"]
    else:
        out = directory / label
        attempt = 1
        while out.exists():
            attempt += 1
            out = directory / f"{label}-{attempt:02d}"
        out.mkdir()
        measure(row, patch, targets, out)
    files = {name: sha256((out / name).read_bytes()).hexdigest() for name in ("pytest.log", "repository.json")}
    results = json.loads((out / "repository.json").read_bytes())["tests"]
    _check(targets, results)
    expected = {"input": fingerprint, "folder": out.name, "files": files}
    if receipt.exists():
        if expected != json.loads(receipt.read_bytes()):
            raise ValueError("Changed visible evidence")
    else:
        _write(receipt, expected)
    return results


def replay(row: dict, patch: str, root: Path) -> dict:
    instance = row["instance_id"]
    directory = root / instance
    directory.mkdir(parents=True, exist_ok=True)
    identity = {"instance_id": instance, "sha256": sha256(patch.encode()).hexdigest()}
    plan = directory / "plan.json"
    summary = directory / "summary.json"
    if plan.exists():
        saved = json.loads(plan.read_bytes())
        targets = saved["targets"]
        if saved != identity | {"targets": targets} or not isinstance(targets, list) or len(targets) > 32:
            raise ValueError("Changed development test plan")
    else:
        if summary.exists() or (directory / "base.json").exists() or (directory / "draft.json").exists():
            raise ValueError("Missing original visible plan")
        with sandbox(row) as env:
            targets = select_targets(env, row["problem_statement"], patch, limit=32)
        _write(plan, identity | {"targets": targets})
    if summary.exists() and any(not (directory / f"{label}.json").exists() for label in ("base", "draft")):
        raise ValueError("Missing completed visible evidence")
    base = _side(row, "", targets, directory, "base")
    draft = _side(row, patch, targets, directory, "draft")
    result = identity | {"targets": targets, "base": base, "draft": draft}
    if summary.exists():
        if json.loads(summary.read_bytes()) != result:
            raise ValueError("Changed visible summary")
    else:
        _write(summary, result)
    print(instance, len(targets), dict(transitions(result)), flush=True)
    return result


def transitions(record: dict) -> Counter:
    for label in ("base", "draft"):
        _check(record["targets"], record[label])
    return Counter((record["base"][t], record["draft"][t]) for t in record["targets"])


def inputs(root: Path) -> list[tuple[dict, str]]:
    source = Run(root, "dev-01-source")
    manifest = verify(source)
    rows = cases(root)
    if manifest["sha256"] != SOURCE or manifest["nonempty"] != len(rows):
        raise ValueError("Unexpected frozen source run")
    tasks = []
    for row, record in zip(rows, manifest["cases"], strict=True):
        candidate = (source.frozen / row["instance_id"] / "candidate.patch").read_bytes()
        if any(row[k] != record[k] for k in ("instance_id", "base_commit", "image")) or (
            sha256(candidate).hexdigest() != record["sha256"]
        ):
            raise ValueError("Frozen source does not match the public development task")
        tasks.append((row, candidate.decode()))
    return tasks


def main(name: str, workers: int = typer.Option(3, min=1, max=3)) -> None:
    if not re.fullmatch(r"visible-[a-z0-9-]+", name):
        raise ValueError("Expected visible-*")
    logging.disable(logging.CRITICAL)
    tasks = inputs(ROOT)
    root = ROOT / "runs/v11" / name
    root.mkdir(exist_ok=True, parents=True)
    print("Verified", len(tasks), "frozen dev patches", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda pair: replay(*pair, root), tasks))
    totals = sum((transitions(r) for r in results), Counter())
    print("Complete", len(results), "without targets", sum(not r["targets"] for r in results), dict(totals))


if __name__ == "__main__":
    typer.run(main)
