"""Prepare the held-out B4.2 splits and materialize only Python source, never run repository code."""

import hashlib
import json
import re
import subprocess
import tarfile
from collections import defaultdict
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "bench/data"
CACHE = ROOT / "cache/b42-repos"
SEED = 20261212


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def dataset(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            item = json.loads(line)
            yield item


def plans():
    previous = {t["instance_id"] for t in read(ROOT / "bench/scripts/lite-dev-10.json")}
    dev = list(dataset(DATA / "swe-bench-lite-dev.jsonl"))
    test = list(dataset(DATA / "agent-view-test.jsonl"))
    return split_tasks(dev, test, previous)


def split_tasks(dev: list[dict], test: list[dict], previous: set[str]) -> dict:
    if len(dev) != 23 or len(previous) != 10 or len(test) != 300:
        raise ValueError("Unexpected Lite split or previous manifest")
    dev = [t for t in dev if t["instance_id"] not in previous]
    sample = first_cohort(test)
    if {t["repo"] for t in test} & {t["repo"] for t in dev}:
        raise ValueError("Expected twelve unseen repositories")
    if len(dev) != 13 or len(sample) != 30 or len({t["instance_id"] for t in dev + sample}) != 43:
        raise ValueError("Split mismatch or duplicate task")
    fields = ("instance_id", "repo", "base_commit", "problem_statement")
    return {
        name: [{k: row[k] for k in fields} for row in tasks]
        for name, tasks in [("dev13", dev), ("test30", sample)]
    }


def first_cohort(test: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for t in test:
        groups[t["repo"]].append(t)
    if len(groups) != 12:
        raise ValueError("Expected twelve unseen repositories")
    # One per repository, then largest remainders on the unused population.
    remaining = 30 - len(groups)
    total = len(test) - len(groups)
    weights = {r: (len(items) - 1) * remaining for r, items in groups.items()}
    quota = {r: 1 + w // total for r, w in weights.items()}
    for r in sorted(groups, key=lambda r: (-(weights[r] % total), r))[
        : 30 - sum(quota.values())
    ]:
        quota[r] += 1
    sample = []
    for repo in sorted(groups):
        ranked = sorted(
            groups[repo],
            key=lambda t: hashlib.sha256(
                f"{SEED}:{t['instance_id']}".encode()
            ).digest(),
        )
        sample.extend(ranked[: quota[repo]])
    return sample


def check_archive(archive, rev):
    if archive.pax_headers.get("comment") != rev:
        raise ValueError(f"Archive base commit mismatch: {rev}")


def snapshot(task):
    rev, repo = task["base_commit"], task["repo"]
    if not re.fullmatch("[0-9a-f]{40}", rev) or not re.fullmatch(
        r"[\w.-]+/[\w.-]+", repo
    ):
        raise ValueError("Invalid GitHub ID")
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{rev}.tar.gz"
    if not path.exists():
        part = path.with_suffix(".part")
        subprocess.run(
            [
                "curl.exe",
                "-q",
                "-fsSL",
                "--proto",
                "=https",
                "--retry",
                "2",
                "--retry-delay",
                "3",
                "--connect-timeout",
                "20",
                "--max-time",
                "360",
                "-o",
                str(part),
                f"https://codeload.github.com/{repo}/tar.gz/{rev}",
            ],
            check=True,
        )
        with tarfile.open(part, "r:gz") as archive:
            check_archive(archive, rev)
        part.replace(path)
    return path


def extract(path, rev, dest):
    seen = set()
    with tarfile.open(path, "r:gz") as archive:
        check_archive(archive, rev)
        for member in archive:
            if not member.isfile() or not member.name.lower().endswith(".py"):
                continue
            prefix, _, name = member.name.partition("/")
            if (
                not prefix.endswith("-" + rev)
                or not name
                or "\\" in name
                or ":" in name
            ):
                raise ValueError(member.name)
            if any(
                p in {"", ".", ".."}
                or p.rstrip(" .") != p
                or PureWindowsPath(p).is_reserved()
                for p in name.split("/")
            ):
                raise ValueError(name)
            target = (dest / name).resolve()
            if not target.is_relative_to(dest.resolve()) or target in seen:
                raise ValueError(f"Unsafe or colliding path: {name}")
            seen.add(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    if not seen:
        raise ValueError("No Python files")
