"""Freeze repository-balanced evaluation cohorts using public IDs and immutable image references."""

import argparse
import hashlib
from collections import defaultdict
from pathlib import Path

from b42_sources import read, sha, write

FIELDS = {"instance_id", "repo", "base_commit", "problem_statement", "image", "image_id", "sha256"}
SEED = "B42-B46-20261212"


def make_cohorts(tasks: list[dict]) -> dict:
    pools = defaultdict(list)
    seen = set()
    for task in tasks:
        if set(task) != FIELDS or task["instance_id"] in seen:
            raise ValueError("Expected unique public snapshot records")
        seen.add(task["instance_id"])
        pools[task["repo"]].append(task)
    if not seen:
        raise ValueError("Empty cohort")
    primary, extension = [], []
    for _, pool in sorted(pools.items()):
        pool.sort(key=lambda row: hashlib.sha256((SEED + ":" + row["instance_id"]).encode()).hexdigest())
        used = set()
        for record in pool:
            if record["base_commit"] in used:
                continue
            dest = primary if not used else extension
            dest.append({k: record[k] for k in ("instance_id", "base_commit", "repo", "image_id", "sha256")})
            used.add(record["base_commit"])
            if len(used) >= 2:
                break
    return {"seed": SEED, "available": len(tasks), "primary": primary, "extension": extension}


def freeze(tasks: Path, dest: Path) -> dict:
    plan = make_cohorts(read(tasks)) | {"manifest_sha256": sha(tasks)}
    if dest.exists():
        if read(dest) != plan:
            raise ValueError("Cohort already frozen and does not match")
    else:
        write(dest, plan)
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    plan = freeze(args.tasks, args.dest)
    for wave in ("primary", "extension"):
        print(wave, len(plan[wave]), " ".join(t["instance_id"] for t in plan[wave]))
    print("Plan SHA256", sha(args.dest))
