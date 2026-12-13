"""Rebuild only the frozen public Test inputs in a fresh data directory. Never pulls images or calls a model."""

import hashlib
import re
import shutil
from pathlib import Path

import pyarrow.parquet as pq
import typer
from b42_holdout import archive
from b42_prepare import PUBLIC_FIELDS
from b42_sources import read, sha, write
from b_protocol import public_id
from b_runtime import image_for

ROSTER = Path(__file__).with_name("team_test20.json")


def match_public(parquet: Path, plan: dict) -> list[dict]:
    pins = plan["primary"] + plan["extension"]
    keys = [p["instance_id"] for p in pins]
    if not pins or len(keys) != len(set(keys)) or len({p["base_commit"] for p in pins}) != len(keys):
        raise ValueError("Expected distinct cases and base revisions")
    rows = pq.read_table(parquet, columns=list(PUBLIC_FIELDS), filters=[("instance_id", "in", keys)]).to_pylist()
    lookup = {t["instance_id"]: t for t in rows}
    if len(rows) != len(pins) or lookup.keys() != set(keys):
        raise ValueError("Missing or repeated public inputs")
    result = []
    for pin in pins:
        record = lookup[pin["instance_id"]]
        if (
            not re.fullmatch("[0-9a-f]{40}", record["base_commit"])
            or record["repo"] != pin["repo"]
            or record["base_commit"] != pin["base_commit"]
            or hashlib.sha256(record["problem_statement"].encode()).hexdigest() != pin["issue_sha256"]
        ):
            raise ValueError(f"Public task changed: {record['instance_id']}")
        result.append(record)
    return result


def prepare(parquet: Path, home: Path, cache: Path | None = None, roster: Path = ROSTER) -> None:
    """Build holdout01 and a stand-alone cohort01 for independent two-control calibration."""
    bench = home / "bench"
    data = bench / "holdout01"
    cohort = bench / "cohort01.json"
    if any(p.exists() for p in [data / "tasks.json", cohort, bench / "eligible01.json"]):
        raise ValueError("Use a new comparison directory")
    plan = read(roster)
    tasks = match_public(parquet, plan)
    pins = plan["primary"] + plan["extension"]
    for task, pin in zip(tasks, pins, strict=True):
        image = image_for(task, fixed=False)
        if image["digest"] != pin["image_id"]:
            raise ValueError(f"Image changed: {task['instance_id']}")
        task.update(image=image["name"], image_id=image["digest"])
    archives = data / "archives"
    archives.mkdir(parents=True, exist_ok=True)
    sources = []
    for task, pin in zip(tasks, pins, strict=True):
        path = archives / (task["base_commit"] + ".tar.gz")
        if cache and not path.exists():
            source = cache / path.name
            if sha(source) != pin["sha256"]:
                raise ValueError(f"Wrong cached source for {task['instance_id']}")
            shutil.copyfile(source, path)
        record = archive(task, archives)
        if record["sha256"] != pin["sha256"]:
            raise ValueError(f"Archive changed: {task['instance_id']}")
        sources.append(record)
    write(data / "tasks.json", sources)
    records = [public_id(t) for t in sources]
    split = len(plan["primary"])
    write(
        cohort,
        {
            "seed": plan["seed"],
            "manifest_sha256": sha(data / "tasks.json"),
            "roster_sha256": sha(roster),
            "primary": records[:split],
            "extension": records[split:],
        },
    )
    print(f"Prepared {len(sources)} public inputs. Run original and reference controls before inference.")


if __name__ == "__main__":
    typer.run(prepare)
