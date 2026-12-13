"""Collect fresh repository baselines before the first API call."""

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v13.cohort import emit, read, sha
from experiments.v131.inputs import OUT, drafts, prepare
from experiments.v131.visible import compare, measure, targets

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def folder(row: dict) -> Path:
    return OUT / "baseline" / row["instance_id"]


def inspect(row: dict) -> dict:
    root = folder(row)
    nodes = targets(row)
    info = read(root / "context.json")
    if info["targets"] != nodes or len(nodes) != 32:
        raise ValueError("Unexpected repository tests")
    cases = {side: read(root / side / "repository.json")["tests"] for side in ("base", "current")}
    if any(d.keys() != set(nodes) for d in cases.values()):
        raise ValueError("Inconsistent test receipts")
    report = compare(cases["base"], cases["current"], cases["current"])
    return {
        "instance_id": row["instance_id"],
        "image": row["image"],
        "head": row["base_commit"],
        "current": sha(row["current"].encode()),
        "first": sha(row["first"].encode()),
        "context": sha((root / "context.json").read_bytes()),
        "tests": cases,
        "lost": report["regressions"],
    }


def baseline(row: dict) -> dict:
    root = folder(row)
    if not (root / "context.json").exists():
        prepare(row, targets(row), root)
    for side, patch in (("base", ""), ("current", row["current"])):
        if not (root / side).exists():
            measure(row, patch, root / side)
    result = inspect(row)
    dest = root / "summary.json"
    if dest.exists():
        if read(dest) != result:
            raise ValueError("Unexpected evidence")
    else:
        emit(dest, result)
    print(row["instance_id"], "lost", len(result["lost"]), "of", len(result["tests"]["current"]), flush=True)
    return result


@app.command()
def collect() -> None:
    logging.disable(logging.CRITICAL)
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(baseline, drafts()))
    print("Offline only", len(outcomes), "pinned development tasks", flush=True)


if __name__ == "__main__":
    app()
