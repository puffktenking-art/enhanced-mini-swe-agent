"""Offline B4.2 paired audit. Predictions are complete before the scoring process sees any patch."""

import argparse
import hashlib
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from statistics import mean

import pyarrow.parquet as pq
from b42_prepare import PUBLIC_FIELDS
from b42_scoring import csv_table, metrics, targets
from b42_sources import extract, read, sha, write

from minisweagent.enhanced.guidance import COMBINED
from minisweagent.enhanced.repository.c_context import build_c_context, render_c_context
from minisweagent.enhanced.repository.retrieval import RepositoryIndex, retrieve_variant
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import VARIANTS, refine
from minisweagent.enhanced.repository.v4.evidence import SourceMap
from minisweagent.enhanced.repository.v4.focus import FOCUS, focus
from minisweagent.enhanced.repository.v4.links import LINKED, linked_delivery
from minisweagent.enhanced.repository.v4.navigation import LIGHT, PREFIX, render_navigation
from minisweagent.enhanced.repository.v4.policy import ADAPTIVE, deliver
from minisweagent.enhanced.repository.v4.trace import TRACE, traced_delivery


def _locations(ranked, repo: Path) -> list[dict]:
    result = []
    for hit in ranked.hits:
        lines = (repo / hit.path).read_text(encoding="utf-8").splitlines()
        if not (1 <= hit.start_line <= hit.end_line <= len(lines)):
            raise ValueError(f"Invalid candidate bounds {hit.path}:{hit.start_line}")
        if "\n".join(lines[hit.start_line - 1 : hit.end_line]) != hit.snippet:
            raise ValueError("Mismatched source excerpt")
        item = asdict(hit)
        item["source_sha256"] = hashlib.sha256(item.pop("snippet").encode()).hexdigest()
        result.append(item)
    return result


def predict(job: tuple[dict, Path, Path]) -> None:
    task, data, out = job
    repo_id, revision = task["instance_id"], task["base_commit"]
    archive = data / "archives" / f"{revision}.tar.gz"
    if sha(archive) != task["sha256"]:
        raise ValueError(f"Changed archive for {repo_id}")
    dest = out / "predictions" / repo_id
    dest.mkdir(parents=True, exist_ok=True)
    enc = local_encoding()
    if enc is None:
        raise ValueError("Set TIKTOKEN_CACHE_DIR to a populated o200k_base cache")
    issue = task["problem_statement"]
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        repo = Path(tmp)
        extract(archive, revision, repo)
        index = RepositoryIndex.create(repo, revision)
        ranked = retrieve_variant(repo, revision, issue, index=index, variant="issue_graph")
        v1 = _locations(ranked, repo)
        contexts = {"V1": v1}
        for variant in ("bm25", "bm25_graph"):
            contexts[variant] = _locations(retrieve_variant(repo, revision, issue, index=index, variant=variant), repo)
        for variant in VARIANTS[1:]:
            contexts[variant] = _locations(refine(index, issue, ranked, variant), repo)
        full = build_c_context(ranked, repo)
        full["instructions"] = full["instructions"].replace(
            "Candidates retain V1 rank and scores.",
            "Use V1 rank order. Local scores are not comparable across retrieval stages.",
        )
        light = render_navigation(ranked)
        expected = [f"#{i} {h['path']}:{h['start_line']}-{h['end_line']} {h['symbol']}" for i, h in enumerate(v1, 1)]
        if expected != light.splitlines()[1 : 1 + len(expected)] or _locations(ranked, repo) != v1:
            raise ValueError("Lost or reordered Light candidates")
        prompts = {"V1": PREFIX + render_c_context(full), LIGHT: PREFIX + light}
        contexts[LIGHT] = v1
        sources = SourceMap(index)
        selection = deliver(issue, ranked, sources)
        focused = focus(index, issue, ranked, sources)
        contexts[FOCUS] = _locations(focused, repo)
        prompts[FOCUS] = PREFIX + render_navigation(focused)
        combined = deliver(issue, focused, sources)
        contexts[COMBINED] = contexts[FOCUS][: combined.shown]
        prompts[COMBINED] = PREFIX + combined.text if combined.text else ""
        for label, render in ((LINKED, linked_delivery), (TRACE, traced_delivery)):
            delivery, extras = render(index, issue, focused, sources)
            prompts[label] = PREFIX + delivery.text if delivery.text else ""
            addresses = contexts[FOCUS][: delivery.shown]
            for anchor in extras:
                if not (repo / anchor.path).is_file() or anchor.symbol not in prompts[label]:
                    raise ValueError("Undisplayed or missing source address")
                addresses.append({"path": anchor.path, "start_line": anchor.line, "symbol": anchor.symbol})
            contexts[label] = addresses[:8]
        if not {h.path for h in ranked.hits} <= {h.path for h in focused.hits}:
            raise ValueError("Lost a V1 file during function refinement")
        contexts[ADAPTIVE] = v1[: selection.shown]
        prompts[ADAPTIVE] = PREFIX + selection.text if selection.text else ""
        token_counts = {}
        for label, prompt in prompts.items():
            (dest / f"{label}.txt").write_bytes(prompt.encode())
            token_counts[label] = len(enc.encode_ordinary(prompt))
        write(
            dest / "ranking.json",
            {"task": task, "methods": contexts, "tokens": token_counts, "confidence": asdict(selection.confidence)},
        )
        print(repo_id, token_counts, flush=True)


def evaluate(data: Path, out: Path, labels: Path) -> dict:
    plan = read(data / "tasks.json")
    predictions = [read(out / "predictions" / t["instance_id"] / "ranking.json") for t in plan]
    if not plan or [p["task"] for p in predictions] != plan:
        raise ValueError("Mismatched inputs")
    references = {r["instance_id"]: r for r in pq.read_table(labels, columns=[*PUBLIC_FIELDS, "patch"]).to_pylist()}
    results = []
    for p in predictions:
        task = p["task"]
        key = task["instance_id"]
        if any(task[k] != references[key][k] for k in PUBLIC_FIELDS):
            raise ValueError(f"Wrong reference for {key}")
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            rev = task["base_commit"]
            archive = data / "archives" / f"{rev}.tar.gz"
            if sha(archive) != task["sha256"]:
                raise ValueError(f"Changed scoring archive for {key}")
            extract(archive, rev, Path(tmp))
            files, functions, _ = targets(Path(tmp), references[key]["patch"])
        for method, hits in p["methods"].items():
            row = {"id": key, "method": method, "tokens": p["tokens"].get(method), "locations": len(hits)}
            row["level"] = p.get("confidence", {}).get("level", "")
            results.append(row | metrics(hits, files, "file") | metrics(hits, functions, "function"))
    csv_table(out / "paired.csv", results)
    report = {}
    for method in predictions[0]["methods"]:
        rows = [r for r in results if r["method"] == method]
        tokens = [r["tokens"] for r in rows if r["tokens"] is not None]
        stats = {"n": len(rows), "locations": sum(r["locations"] for r in rows)}
        if tokens:
            stats.update(mean_tokens=round(mean(tokens), 1), max_tokens=max(tokens))
        for level in ("file", "function"):
            valid = [r for r in rows if r[f"{level}_mrr@8"] is not None]
            stats[level] = {
                "eligible": len(valid),
                "hits": {str(k): sum(r[f"{level}_hit@{k}"] for r in valid) for k in (1, 3, 5, 8)},
                "mrr": round(mean(r[f"{level}_mrr@8"] for r in valid), 4) if valid else None,
            }
        report[method] = stats
        print(method, stats)
    for level in ("high", "medium", "low"):
        group = [r for r in results if r["method"] == "V1" and r["level"] == level]
        if group:
            report[level] = {"n": len(group)}
            for field in ("function_hit@8", "file_hit@8", "function_hit@1"):
                values = [r[field] for r in group if r[field] is not None]
                report[level][field] = [sum(values), len(values)]
            print(level, report[level])
    write(out / "summary.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--score", type=Path, help="Separate invocation, only after running predictions")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if args.score:
        evaluate(args.data, args.out, args.score)
    else:
        args.out.mkdir(parents=True, exist_ok=False)
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(predict, ((t, args.data, args.out) for t in read(args.data / "tasks.json"))))
