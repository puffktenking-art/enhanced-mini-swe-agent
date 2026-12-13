"""Apply the same source admission policy to all frozen development predictions."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v10.sandbox import cases, sandbox
from experiments.v10.score import ROOT, Run, digest, encode, freeze_run, verify
from minisweagent.enhanced.v101 import admit


def policy_hashes() -> dict[str, str]:
    root = Path(__file__).resolve().parents[2]
    paths = [
        Path(__file__),
        *(root / "experiments/v10").glob("*.py"),
        root / "src/minisweagent/enhanced/v10/checkpoint.py",
        root / "src/minisweagent/enhanced/v101/__init__.py",
        root / "src/minisweagent/enhanced/v101/submission.py",
    ]
    return {path.relative_to(root).as_posix(): digest(path.read_bytes()) for path in paths}


def review(source: Run, row: dict, record: dict) -> tuple[dict, bytes, dict]:
    case = row["instance_id"]
    if any(row[k] != record[k] for k in ("instance_id", "base_commit", "image")):
        raise ValueError("Unverified development base")
    patch = (source.frozen / case / "candidate.patch").read_bytes()
    if digest(patch) != record["sha256"]:
        raise ValueError("Changed candidate")
    if patch:
        with sandbox(row) as env:
            mode, clean = admit(env, patch.decode(), origin=record["origin"], expected_head=row["base_commit"])
        output = clean.encode()
    else:
        mode, output = "empty", b""
    # Preserve the original generation receipts. This is a projection, never another model run.
    result = record | {
        "sha256": digest(output),
        "origin": record["origin"] if output else "empty",
        "bytes": len(output),
    }
    audit = {
        "instance_id": case,
        "mode": mode,
        "raw_sha256": record["sha256"],
        "sha256": result["sha256"],
        "raw_origin": record["origin"],
    }
    return result, output, audit


def finalize(source: Run, target: Run, workers: int) -> dict:
    if source.root != target.root or source.public_digest != target.public_digest or not 1 <= workers <= 4:
        raise ValueError("Use the same development workspace with one to four workers")
    folder = target.directory / target.name
    if any(
        p.exists() for p in (folder, target.frozen, target.official, target.directory / f"{target.name}-audit.json")
    ):
        raise FileExistsError("Use a fresh development run name")
    original = verify(source)
    rows = {row["instance_id"]: row for row in cases(source.root)}
    policy = policy_hashes()
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(review, source, rows[r["instance_id"]], r) for r in original["cases"]]
        results = [future.result() for future in futures]
    if verify(source) != original or policy_hashes() != policy:
        raise ValueError("Source or validation policy changed during review")
    folder.mkdir(exist_ok=False)
    for result, patch, _ in results:
        out = folder / result["instance_id"]
        out.mkdir()
        (out / "candidate.patch").write_bytes(patch)
        (out / "result.json").write_bytes(encode(result))
    derived = freeze_run(target)
    if derived["cases"] != [result for result, _, _ in results]:
        raise ValueError("Output changed while freezing")
    audit = {
        "split": "dev",
        "source": source.name,
        "target": target.name,
        "source_predictions_sha256": original["sha256"],
        "predictions_sha256": derived["sha256"],
        "new_generation_calls": 0,
        "new_generation_cost_usd": 0,
        "policy": policy,
        "counts": dict(Counter(a["mode"] for _, _, a in results)),
        "cases": [a for _, _, a in results],
    }
    with (folder / "source-audit.json").open("xb") as out:
        out.write(encode(audit))
    return audit


def main(source: str, target: str, workers: int = typer.Option(4, min=1, max=4)) -> None:
    """Revalidate all development cases without consulting a score or a model."""
    logging.disable(logging.CRITICAL)
    audit = finalize(Run(ROOT, source), Run(ROOT, target), workers)
    print(audit["counts"], audit["predictions_sha256"], sep="\n")


if __name__ == "__main__":
    typer.run(main)
