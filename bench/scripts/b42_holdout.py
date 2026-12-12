"""Pre-register usable Lite Test snapshots excluding the earlier B cohorts. No scoring fields."""

import argparse
import re
import subprocess
import tarfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from b42_prepare import PUBLIC_FIELDS
from b42_sources import check_archive, first_cohort, read, sha, write
from b42_v3 import sample


def earlier(test: list[dict]) -> list[dict]:
    """Reproduce the two earlier 30-item stratified samples without the original D-drive manifests."""
    first = first_cohort(test)
    used = first + sample(first, test)
    if len(used) != 60:
        raise ValueError("Could not reproduce the two published samples")
    return used


def plan(public: list[dict], previous: set[str], images: dict[str, str]) -> dict:
    if len(public) != 300 or any(set(t) != set(PUBLIC_FIELDS) for t in public):
        raise ValueError("Use the 300 public tasks without any scoring fields")
    excluded = {t["base_commit"] for t in earlier(public)}
    excluded.update(t["base_commit"] for t in public if t["instance_id"] in previous)
    selected = []
    for task in sorted(public, key=lambda t: t["instance_id"]):
        image = "swebench/sweb.eval.x86_64." + task["instance_id"].replace("__", "_1776_").lower() + ":latest"
        if task["base_commit"] not in excluded and image in images:
            selected.append(task | {"image": image, "image_id": images[image]})
    return {"excluded_revisions": sorted(excluded), "available": selected}


def archive(task: dict, dest: Path) -> dict:
    commit, image = task["base_commit"], task["image_id"]
    if not (re.fullmatch("[a-f0-9]{40}", commit) and re.fullmatch("sha256:[a-f0-9]{64}", image)):
        raise ValueError("Invalid commit or image digest")
    path = dest / f"{commit}.tar.gz"
    if not path.exists():
        part = path.with_suffix(".part")
        command = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--pull=never",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=1g",
            "--cpus=1",
            "--entrypoint",
            "git",
            image,
            "-C",
            "/testbed",
            "archive",
            "--format=tar.gz",
            f"--prefix=repo-{commit}/",
            commit,
            "--",
            "*.py",
        ]
        with part.open("wb") as stream:
            subprocess.run(command, stdout=stream, check=True, timeout=180)
        with tarfile.open(part, "r:gz") as tar:
            check_archive(tar, commit)
        part.replace(path)
    with tarfile.open(path, "r:gz") as tar:
        check_archive(tar, commit)
    print(task["instance_id"], path.stat().st_size, flush=True)
    return task | {"sha256": sha(path)}


def prepare(public: Path, previous: Path, dest: Path) -> None:
    images = subprocess.check_output(
        ["docker", "image", "ls", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}"], text=True
    )
    manifest = plan(read(public), set(read(previous)), dict(line.split() for line in images.splitlines()))
    if not manifest["available"]:
        raise ValueError("No eligible local images")
    file = dest / "selection.json"
    if file.exists() and read(file) != manifest:
        raise ValueError("Selection has changed; use a new output directory")
    write(file, manifest)
    cache = dest / "archives"
    cache.mkdir(exist_ok=True)
    items = manifest["available"]
    print(len(items), Counter(x["repo"] for x in items), flush=True)
    unique = {t["base_commit"]: t for t in items}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = {k: pool.submit(archive, t, cache) for k, t in unique.items()}
        tasks = [t | {"sha256": results[t["base_commit"]].result()["sha256"]} for t in items]
    write(dest / "tasks.json", tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    prepare(args.public, args.previous, args.dest)
