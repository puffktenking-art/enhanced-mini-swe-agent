"""Freeze repository-balanced evaluation cohorts using public IDs and immutable image references."""

import argparse
import hashlib
from collections import defaultdict
from pathlib import Path

from b42_sources import read, sha, write

FIELDS = {"instance_id", "repo", "base_commit", "problem_statement", "image", "image_id", "sha256"}
SEED = "B42-B46-20261212"


def order(row: dict) -> str:
    return hashlib.sha256((SEED + ":" + row["instance_id"]).encode()).hexdigest()


def public_id(record: dict) -> dict:
    return {k: record[k] for k in ("instance_id", "base_commit", "repo", "image_id", "sha256")}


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
        pool.sort(key=order)
        used = set()
        for record in pool:
            if record["base_commit"] in used:
                continue
            dest = primary if not used else extension
            dest.append(public_id(record))
            used.add(record["base_commit"])
            if len(used) >= 2:
                break
    return {"seed": SEED, "available": len(tasks), "primary": primary, "extension": extension}


def freeze(tasks: Path, dest: Path, *, prior: Path | None = None, extra: int = 0) -> dict:
    records = read(tasks)
    plan = make_cohorts(records) | {"manifest_sha256": sha(tasks)}
    if prior is not None or extra:
        if prior is None or read(prior) != plan or extra <= 0:
            raise ValueError("Supplement requires the unchanged first cohort and a positive sample size")
        original = plan["primary"] + plan["extension"]
        seen = {(row["repo"], row["base_commit"]) for row in original}
        # Take one new revision per repository before considering a second, regardless of any agent grades.
        depth = defaultdict(int)
        remaining = []
        for row in sorted(records, key=order):
            location = row["repo"], row["base_commit"]
            if location in seen:
                continue
            seen.add(location)
            depth[row["repo"]] += 1
            remaining.append((depth[row["repo"]], order(row), public_id(row)))
        if len(remaining) < extra:
            raise ValueError("Insufficient unused source revisions")
        supplement = [task for _, _, task in sorted(remaining)[:extra]]
        plan.update(primary=original, extension=supplement, prior_sha256=sha(prior))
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
    parser.add_argument("--prior", type=Path, help="Frozen first cohort, independent of model outcomes")
    parser.add_argument("--extra", type=int, default=0)
    args = parser.parse_args()
    plan = freeze(args.tasks, args.dest, prior=args.prior, extra=args.extra)
    for wave in ("primary", "extension"):
        print(wave, len(plan[wave]), " ".join(t["instance_id"] for t in plan[wave]))
    print("Plan SHA256", sha(args.dest))
