"""Prepare isolated, label-free SWE-bench Lite inputs and pinned Python snapshots for B."""

import argparse
import hashlib
import re
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow.parquet as pq
import requests
from b42_sources import check_archive, write
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

PUBLIC_FIELDS = ("instance_id", "repo", "base_commit", "problem_statement")


def tasks(parquet: Path) -> list[dict]:
    rows = pq.read_table(parquet, columns=list(PUBLIC_FIELDS)).to_pylist()
    if not rows or len({r["instance_id"] for r in rows}) != len(rows):
        raise ValueError("Empty or duplicate tasks")
    for task in rows:
        if not (
            re.fullmatch(r"[\w.-]+/[\w.-]+", task["repo"])
            and re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", task["instance_id"])
            and re.fullmatch("[0-9a-f]{40}", task["base_commit"])
            and task["instance_id"].startswith(task["repo"].replace("/", "__") + "-")
        ):
            raise ValueError("Invalid task identifier or revision")
    return sorted(rows, key=lambda r: r["instance_id"])


def download(task: dict, cache: Path) -> dict:
    revision = task["base_commit"]
    path = cache / f"{revision}.tar.gz"
    if not path.is_file():
        url = f"https://codeload.github.com/{task['repo']}/tar.gz/{revision}"
        part = path.with_suffix(".part")
        with requests.Session() as session:
            policy = Retry(total=4, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
            session.mount("https://", HTTPAdapter(max_retries=policy))
            with session.get(url, stream=True, timeout=(15, 120)) as response:
                response.raise_for_status()
                with part.open("wb") as f:
                    for chunk in response.iter_content(1 << 18):
                        f.write(chunk)
        with tarfile.open(part, "r:gz") as archive:
            check_archive(archive, revision)
        part.replace(path)
    with tarfile.open(path, "r:gz") as archive:
        check_archive(archive, revision)
    with path.open("rb") as f:
        return task | {"sha256": hashlib.file_digest(f, "sha256").hexdigest()}


def prepare(parquet: Path, output: Path, workers: int, selected: set[str] | None = None) -> None:
    cache = output / "archives"
    cache.mkdir(parents=True, exist_ok=True)
    plan = tasks(parquet)
    if selected is not None:
        plan = [t for t in plan if t["instance_id"] in selected]
        if not plan or len(plan) != len(selected):
            raise ValueError("Selected instances missing")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        unique = {t["base_commit"]: t for t in plan}
        pending = {rev: pool.submit(download, t, cache) for rev, t in unique.items()}
        verified = []
        for t in plan:
            verified.append(t | {"sha256": pending[t["base_commit"]].result()["sha256"]})
            print(t["instance_id"], verified[-1]["sha256"][:12], flush=True)
    write(output / "tasks.json", verified)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parquet", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args()
    prepare(args.parquet, args.output, args.workers, set(args.only) if args.only else None)
