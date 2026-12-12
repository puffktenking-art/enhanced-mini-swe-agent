"""Run one split only. A complete Dev run locks the methods, score protocol and blind Test manifest."""

import argparse
import json
import os
import platform
import subprocess
import tarfile
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from b42_scoring import METHODS, score, summarize
from b42_sources import (
    DATA,
    ROOT,
    SEED,
    dataset,
    extract,
    plans,
    read,
    sha,
    snapshot,
    write,
)
from minisweagent.enhanced.repository import retrieval
from minisweagent.enhanced.repository.shared_context import local_encoding

OUT = ROOT / "bench/runs/b42-dev13-test30"
SCRIPTS = Path(__file__).parent


def same_or_write(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError(
                f"Frozen settings differ. Preserve previous results and use a new run directory: {path}"
            )
    else:
        write(path, value)


def protocol(splits):
    repo = Path(retrieval.__file__).parent
    files = [
        Path(__file__),
        SCRIPTS / "b42_scoring.py",
        SCRIPTS / "b42_sources.py",
        SCRIPTS / "run-b42-offline.ps1",
        *repo.glob("*.py"),
        DATA / "agent-view-test.jsonl",
        DATA / "swe-bench-lite-dev.jsonl",
        SCRIPTS / "lite-dev-10.json",
    ]
    for name, tasks in splits.items():
        manifest = OUT / f"{name}.json"
        same_or_write(manifest, tasks)
        files.append(manifest)
    return {
        "methods": METHODS,
        "top_k": 8,
        "seed": SEED,
        "hash_seed": os.environ["PYTHONHASHSEED"],
        "python": platform.python_version(),
        "token_encoding": "o200k_base",
        "api_calls": 0,
        "selection": "shortest V1 prefix among 3/5/8 retaining >=90% of dev function Hit@8 count; fallback 8",
        "sha256": {str(f.relative_to(ROOT)): sha(f) for f in files},
    }


def run_issue(task, patch, encoding):
    name, rev = task["instance_id"], task["base_commit"]
    source = snapshot(task)
    with tempfile.TemporaryDirectory(dir=ROOT / ".tmp", prefix="b42-") as tmp:
        repo = Path(tmp)
        extract(source, rev, repo)
        start = time.perf_counter()
        index = retrieval.RepositoryIndex.create(repo, rev)
        result = {
            "instance_id": name,
            "base_commit": rev,
            "archive_sha256": sha(source),
            "index_seconds": round(time.perf_counter() - start, 4),
            "parse_errors": index.errors,
            "indexed_files": len(index.edges),
            "methods": {},
        }
        for method, variant in METHODS.items():
            start = time.perf_counter()
            context = retrieval.retrieve_variant(
                repo,
                rev,
                task["problem_statement"],
                variant=variant,
                top_k=8,
                index=index,
            )
            seconds = time.perf_counter() - start
            context = asdict(context)
            count = len(
                encoding.encode_ordinary(
                    json.dumps(context, ensure_ascii=False, indent=2)
                )
            )
            result["methods"][method] = dict(
                seconds=round(seconds, 4), tokens=count, **context
            )
        score(repo, patch, result)
        return result


def run(split):
    if os.environ.get("PYTHONHASHSEED") != "0":
        raise ValueError("Use run-b42-offline.ps1 for deterministic tie breaking.")
    splits = plans()
    settings = protocol(splits)
    same_or_write(OUT / "protocol.json", settings)
    lock = OUT / "freeze.json"
    if split != "dev13":
        if not lock.exists() or read(lock)["protocol"] != settings:
            raise ValueError("Complete Dev and validate freeze.json before Test")
        frozen = read(lock)
        for path, digest in frozen["dev_results"].items():
            if sha(OUT / path) != digest:
                raise ValueError(f"Dev result changed: {path}")
        print(
            "Frozen protocol OK. Test manifest: 30 cases. No Test execution in Check mode.",
            flush=True,
        )
        if split == "check":
            return
    tasks = splits[split]
    folder = OUT / split
    folder.mkdir(parents=True, exist_ok=True)
    encoding = local_encoding()
    if encoding is None:
        raise ValueError("D-drive o200k_base cache missing")
    ids = {t["instance_id"]: t for t in tasks}
    data = DATA / (
        "swe-bench-lite-dev.jsonl" if split == "dev13" else "swe-bench-lite-test.jsonl"
    )
    patches = {}
    for row in dataset(data):
        key = row["instance_id"]
        if key in ids:
            if any(ids[key][k] != row[k] for k in ids[key]):
                raise ValueError(f"Task mismatch: {key}")
            patches[key] = row["patch"]
    if set(patches) != set(ids):
        raise ValueError("Reference set mismatch")
    if split == "test30":
        same_or_write(folder / "references.json", {"sha256": sha(data)})
    results, errors, hashes = [], {}, {}
    for i, task in enumerate(tasks, 1):
        name = task["instance_id"]
        path = folder / "details" / (name + ".json")
        print(f"[{i}/{len(tasks)}] {name}", flush=True)
        try:
            if not path.exists():
                write(path, run_issue(task, patches[name], encoding))
            item = read(path)
            if (
                item["instance_id"] != name
                or item["base_commit"] != task["base_commit"]
                or set(item["methods"]) != set(METHODS)
            ):
                raise ValueError(f"Incompatible result: {path}")
            hashes[path.relative_to(OUT).as_posix()] = sha(path)
            results.append(item)
            print(
                "  function ranks",
                {k: d["metrics"]["function_rank"] for k, d in item["methods"].items()},
                flush=True,
            )
        except (
            OSError,
            ValueError,
            tarfile.TarError,
            subprocess.CalledProcessError,
        ) as error:
            errors[name] = str(error)
            print("  ERROR", error, flush=True)
        write(
            folder / "progress.json",
            {"completed": len(results), "total": len(tasks), "errors": errors},
        )
    if results:
        if split == "dev13":
            counts = {
                k: sum(
                    r["methods"]["V1"]["metrics"][f"function_hit@{k}"] or 0
                    for r in results
                )
                for k in (3, 5, 8)
            }
            chosen = next(
                (k for k, n in counts.items() if counts[8] and 10 * n >= 9 * counts[8]),
                8,
            )
        else:
            chosen = frozen["display_k"]
        summarize(folder, results, len(tasks), chosen if not errors else None)
    if errors:
        raise SystemExit(
            "Incomplete split: see progress.json. Repeat the same command to resume."
        )
    if protocol(splits) != settings:
        raise ValueError("Code changed during evaluation")
    if split == "dev13":
        same_or_write(
            lock,
            {
                "protocol": settings,
                "display_k": chosen,
                "dev_results": hashes,
                "v1_dev_hit_counts": {str(k): n for k, n in counts.items()},
            },
        )
    print(f"Complete: {folder / 'report.md'}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["dev13", "test30", "check"])
    run(parser.parse_args().split)
