"""Paired B4.2 localization only. No agents, model calls, Docker or repository code execution."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tarfile
import tempfile
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import mean

from b42_offline import OUT as PREVIOUS
from b42_offline import same_or_write
from b42_scoring import changes, csv_table, score
from b42_sources import DATA, ROOT, dataset, extract, read, sha, snapshot, write
from minisweagent.enhanced.repository import retrieval, v3
from minisweagent.enhanced.repository.shared_context import local_encoding

OUT = ROOT / "bench/runs/b42-v3-test30"
SEED = "b42-v3-20261212"
SMOKE = ("sphinx-doc__sphinx-7686", "psf__requests-1963")
REFERENCES = DATA / "swe-bench-lite-test.jsonl"


def sample(previous: list[dict], public: list[dict] | None = None) -> list[dict]:
    excluded = {t["instance_id"] for t in previous}
    revisions = {t["base_commit"] for t in previous}
    quota = Counter(t["repo"] for t in previous)
    pool = [
        t
        for t in (dataset(DATA / "agent-view-test.jsonl") if public is None else public)
        if t["instance_id"] not in excluded and t["base_commit"] not in revisions
    ]
    pool.sort(key=lambda t: hashlib.sha256(f"{SEED}:{t['instance_id']}".encode()).digest())
    fields = ("instance_id", "repo", "base_commit", "problem_statement")
    tasks = []
    for repo in sorted(quota):
        candidates = [t for t in pool if t["repo"] == repo]
        tasks.extend({k: t[k] for k in fields} for t in candidates[: quota[repo]])
    if (
        len(excluded) != 30
        or len(tasks) != 30
        or len({t["instance_id"] for t in tasks}) != 30
        or Counter(t["repo"] for t in tasks) != quota
    ):
        raise ValueError("Could not match the previous 30-case repository distribution.")
    return tasks


def prepare(stage: str) -> tuple[list[dict], str]:
    if os.environ.get("PYTHONHASHSEED") != "0":
        raise ValueError("Use run-b42-v3.ps1 for deterministic tie breaking.")
    old = read(PREVIOUS / "freeze.json")["protocol"]
    for rel, digest in old["sha256"].items():
        if sha(ROOT / rel) != digest:
            raise ValueError(f"Original frozen file changed: {rel}")
    previous = read(PREVIOUS / "test30.json")
    tasks = sample(previous)
    files = [Path(__file__), Path(__file__).with_name("run-b42-v3.ps1"), Path(v3.__file__), PREVIOUS / "freeze.json"]
    settings = {
        "sha256": {str(p.relative_to(ROOT)): sha(p) for p in files},
        "methods": list(v3.VARIANTS),
        "control": "issue_graph",
        "top_k": v3.TOP_K,
        "seed": SEED,
        "hash_seed": 0,
        "python": platform.python_version(),
        "primary": "function_hit@3",
        "token_encoding": "o200k_base",
        "sampling": "match previous repo counts, exclude old IDs and base commits, ascending sha256(seed:id)",
        "api_calls": 0,
    }
    print("V1 verified. New Test manifest: 30 issues, 12 repositories, 0 previous IDs or commits.")
    if stage == "smoke":
        tasks = [next(t for t in previous if t["instance_id"] == name) for name in SMOKE]
        settings["smoke"] = list(SMOKE)
    else:
        same_or_write(OUT / "test30.json", tasks)
        settings["manifest_sha256"] = sha(OUT / "test30.json")
        same_or_write(OUT / "freeze.json", settings)
    return tasks, hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def predict(task: dict, repo: Path, encoding) -> dict:
    start = time.perf_counter()
    rev, issue = task["base_commit"], task["problem_statement"]
    index = retrieval.RepositoryIndex.create(repo, rev)
    result = {
        "instance_id": task["instance_id"],
        "base_commit": rev,
        "repo": task["repo"],
        "index_seconds": round(time.perf_counter() - start, 4),
        "parse_errors": index.errors,
        "indexed_files": len(index.edges),
        "methods": {},
    }
    start = time.perf_counter()
    base = v3.retrieve_v3(index, issue, "V1")
    shared = time.perf_counter() - start
    for method in v3.VARIANTS:
        start = time.perf_counter()
        ctx = v3.refine(index, issue, base, method)
        seconds = shared + time.perf_counter() - start
        if len(ctx.hits) > v3.TOP_K or len({v3.key(h) for h in ctx.hits}) != len(ctx.hits):
            raise ValueError(f"{method}: invalid Top-K")
        payload = asdict(ctx)
        count = len(encoding.encode_ordinary(json.dumps(payload, ensure_ascii=False, indent=2)))
        result["methods"][method] = dict(seconds=round(seconds, 4), tokens=count, **payload)
    return result


def evaluate(task: dict, encoding, signature: str) -> dict:
    source = snapshot(task)
    with tempfile.TemporaryDirectory(dir=ROOT / ".tmp", prefix="b42v3-") as tmp:
        repo = Path(tmp)
        extract(source, task["base_commit"], repo)
        result = predict(task, repo, encoding)
        # Load only this issue's reference for scoring after all four rankings are complete.
        row = next(t for t in dataset(REFERENCES) if t["instance_id"] == task["instance_id"])
        if any(row[k] != value for k, value in task.items()):
            raise ValueError("Reference task mismatch")
        score(repo, row["patch"], result)
        edits = changes(row["patch"])
        for data in result["methods"].values():
            for k in (3, 8):
                covered = any(
                    h["start_line"] <= pos <= h["end_line"]
                    for h in data["hits"][:k]
                    for pos in edits.get(h["path"], ())
                )
                data["metrics"][f"location_hit@{k}"] = int(covered) if any(edits.values()) else None
        result.update(archive_sha256=sha(source), protocol=signature)
        return result


def summarize(folder: Path, results: list[dict], total: int) -> None:
    rows, paired, summary = [], [], []
    for item in results:
        comparison = {"issue": item["instance_id"], "eligible": int(bool(item["functions"]))}
        control = item["methods"]["V1"]
        for name, data in item["methods"].items():
            metrics = data["metrics"]
            rank = metrics["function_rank"]
            comparison[name] = (rank or "miss") if item["functions"] else "N/A"
            rows.append(
                dict(
                    issue=item["instance_id"],
                    method=name,
                    **metrics,
                    context_tokens=data["tokens"],
                    search_seconds=data["seconds"],
                    index_seconds=item["index_seconds"],
                    functions=" | ".join(f"{p}:{s}@{n}" for p, s, n in item["functions"]),
                    reasons=" | ".join(h["reason"] for h in data["hits"] if h["reason"].startswith("V3-")),
                )
            )
            if name != "V1":
                for k in (3, 8):
                    key = f"function_hit@{k}"
                    delta = (metrics[key] or 0) - (control["metrics"][key] or 0)
                    comparison[f"{name}_vs_V1@{k}"] = (
                        {1: "gain", -1: "loss", 0: "same"}[delta] if item["functions"] else "N/A"
                    )
        paired.append(comparison)
    for name in v3.VARIANTS:
        group = [r for r in rows if r["method"] == name]
        row = {"method": name, "tasks": len(group), "function_tasks": sum(r["eligible"] for r in paired)}
        for key in group[0]:
            if "@" in key or key in ("context_tokens", "search_seconds"):
                values = [r[key] for r in group if r[key] is not None]
                row[key] = round(mean(values), 6) if values else None
        for k in (3, 8):
            row[f"hits@{k}"] = sum(r[f"function_hit@{k}"] or 0 for r in group)
            for change in ("gain", "loss"):
                row[f"{change}@{k}"] = sum(r.get(f"{name}_vs_V1@{k}") == change for r in paired)
        summary.append(row)
    csv_table(folder / "summary.csv", summary)
    csv_table(folder / "per-issue.csv", rows)
    csv_table(folder / "paired.csv", paired)
    lines = [
        f"# 4.2 函数定位对比（已完成 {len(results)}/{total}）",
        "",
        "主指标为前三名中是否至少有一个参考补丁改动的已有函数。无此类函数的题不计入分母。增减均相对同题 V1。",
        "",
        "|版本|前 3 命中|新增|丢失|前 8 命中|新增|丢失|MRR@8|平均上下文 tokens|",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in summary:
        n = r["function_tasks"]
        lines.append(
            f"|{r['method']}|{r['hits@3']}/{n}|{r['gain@3']}|{r['loss@3']}|{r['hits@8']}/{n}|"
            f"{r['gain@8']}|{r['loss@8']}|{r['function_mrr@8'] if n else 'N/A'}|{r['context_tokens']:.0f}|"
        )
    lines += [
        "",
        "paired.csv 记录每题第一个目标函数的排名。miss 表示前八未命中，N/A 表示无可评分目标。",
        "这是定位评测。上下文长度按序列化结果估算，未调用模型或验证补丁。",
    ]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(stage: str) -> None:
    tasks, signature = prepare(stage)
    encoding = local_encoding()
    if encoding is None or not REFERENCES.is_file():
        raise ValueError("Missing D-drive tokenizer cache or Lite Test data")
    if stage == "check":
        print(f"Check OK. No retrieval or downloads. Manifest: {OUT / 'test30.json'}")
        return
    folder = OUT / ("test30" if stage == "test" else "smoke")
    same_or_write(folder / "references.json", {"sha256": sha(REFERENCES)})
    results, failures = [], {}
    for i, task in enumerate(tasks, 1):
        name = task["instance_id"]
        path = folder / "details" / (name + ".json")
        print(f"[{i}/{len(tasks)}] {name}", flush=True)
        try:
            if stage == "smoke" or not path.exists():
                item = evaluate(task, encoding, signature)
                if stage == "smoke":
                    old = read(PREVIOUS / "test30/details" / path.name)["methods"]["V1"]
                    if item["methods"]["V1"]["hits"] != old["hits"]:
                        raise ValueError("V1 hits differ from archived V1")
                    print("  V1 matches archived hits")
                write(path, item)
            else:
                print("  resume from saved result")
                item = read(path)
            if (
                item["protocol"] != signature
                or item["instance_id"] != name
                or item["base_commit"] != task["base_commit"]
                or list(item["methods"]) != list(v3.VARIANTS)
            ):
                raise ValueError(f"Incompatible result: {path}")
            results.append(item)
        except (OSError, subprocess.CalledProcessError, tarfile.TarError) as exc:
            failures[name] = str(exc)
            print(f"  failed: {exc}")
        write(folder / "progress.json", {"done": len(results), "total": len(tasks), "failures": failures})
    if results:
        summarize(folder, results, len(tasks))
        print(folder / "report.md")
    if failures:
        raise SystemExit("Incomplete. See progress.json and rerun the same command to retry missing tasks.")
    print(f"Completed {len(results)}/{len(tasks)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["check", "smoke", "test"])
    run(parser.parse_args().stage)
