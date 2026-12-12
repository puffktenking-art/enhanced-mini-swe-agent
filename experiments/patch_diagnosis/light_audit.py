"""Offline Dev audit. No model, no Docker, and no downloads."""

import tempfile
from pathlib import Path
from statistics import mean

from b42_scoring import csv_table, targets
from b42_sources import CACHE, DATA, ROOT, dataset, extract, read, sha, write

from minisweagent.enhanced.mini_bc import package_b42, render_hints
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import retrieve_v3
from minisweagent.enhanced.repository.v4.navigation import LIGHT, PREFIX, TARGET_TOKENS


def render_pair(task: dict, repo: Path, dest: Path) -> dict:
    """Same index, two independent calls. Never feed score labels to retrieval."""
    index = RepositoryIndex.create(repo, task["base_commit"])
    pair = {}
    for variant in ("V1", LIGHT):
        ranked = retrieve_v3(index, task["problem_statement"], "V1")
        pair[variant] = package_b42(ranked, repo, variant)
    if pair["V1"]["context"] != pair[LIGHT]["context"]:
        raise ValueError("Context changed in Light")
    dest.mkdir(parents=True, exist_ok=True)
    enc = local_encoding()
    if enc is None:
        raise ValueError("Missing D-drive token cache")
    stats = {"issue": task["instance_id"]}
    for name, variant in (("full", "V1"), ("light", LIGHT)):
        text = PREFIX + render_hints(pair[variant])
        (dest / f"{name}.txt").write_bytes(text.encode())
        stats[name] = len(enc.encode_ordinary(text))
    hits = pair[LIGHT]["context"]["hits"]
    expected = [f"#{n} {h['path']}:{h['start_line']}-{h['end_line']} {h['symbol']}" for n, h in enumerate(hits, 1)]
    if render_hints(pair[LIGHT]).splitlines()[1 : 1 + len(hits)] != expected:
        raise ValueError("Missing or reordered candidate locations")
    write(dest / "hits.json", hits)
    return stats | {"hits": len(hits)}


def audit(folder: Path) -> None:
    old = ROOT / "bench/runs/b42-dev13-test30"
    cached = {t["instance_id"]: t for t in read(ROOT / "bench/scripts/lite-dev-10.json")}
    public = {k: read(Path(t["task"])) for k, t in cached.items()}
    public.update({t["instance_id"]: t for t in read(old / "dev13.json")})
    if len(public) != 23:
        raise ValueError("Expected 23 distinct Dev tasks")
    rows = []
    for i, (key, t) in enumerate(public.items(), 1):
        print(f"[{i}/23] {key}", flush=True)
        dest = folder / key
        with tempfile.TemporaryDirectory(dir=ROOT / ".tmp", prefix="light-dev-") as tmp:
            if key in cached:
                repo = Path(cached[key]["repo"])
                path = ROOT / "bench/runs/b42-v1-ten-250-20261211" / key / "b42/trajectory.json"
                frozen = read(path)["info"]["b42"]["context"]
            else:
                repo = Path(tmp)
                record = read(old / "dev13/details" / f"{key}.json")
                archive = CACHE / (t["base_commit"] + ".tar.gz")
                if sha(archive) != record["archive_sha256"]:
                    raise ValueError(f"Changed Dev archive: {key}")
                extract(archive, t["base_commit"], repo)
                frozen = record["methods"]["V1"]
            row = render_pair(t, repo, dest)
            hits = read(dest / "hits.json")

            def order(items: list) -> list:
                return [(h["path"], h["symbol"], h["start_line"], h["end_line"], h["snippet"]) for h in items]

            if order(hits) != order(frozen["hits"]) or frozen["revision"] != t["base_commit"]:
                raise ValueError(f"Ranking or source differs from archived V1: {key}")
            reference = next(x for x in dataset(DATA / "swe-bench-lite-dev.jsonl") if x["instance_id"] == key)
            if any(reference[k] != t[k] for k in ("repo", "base_commit", "problem_statement")):
                raise ValueError(f"Dev input mismatch: {key}")
            files, functions, _ = targets(repo, reference["patch"])
            row["file_rank"] = next((j for j, h in enumerate(hits, 1) if h["path"] in files), "miss")
            row["function_rank"] = (
                next(
                    (j for j, h in enumerate(hits, 1) if (h["path"], h["symbol"], h["start_line"]) in functions), "miss"
                )
                if functions
                else "N/A"
            )
            rows.append(row)
    csv_table(folder / "audit.csv", rows)
    report = {
        "tasks": len(rows),
        "positions_checked": sum(t["hits"] for t in rows),
        "mean_full": round(mean(t["full"] for t in rows), 1),
        "mean_light": round(mean(t["light"] for t in rows), 1),
        "max_light": max(t["light"] for t in rows),
        "above_target": sum(t["light"] > TARGET_TOKENS for t in rows),
        "eligible": sum(t["function_rank"] != "N/A" for t in rows),
        "function_hits": {
            str(k): sum(isinstance(t["function_rank"], int) and t["function_rank"] <= k for t in rows)
            for k in [1, 3, 8]
        },
    }
    write(folder / "summary.json", report)
    print(report)
    print(folder / "audit.csv")
