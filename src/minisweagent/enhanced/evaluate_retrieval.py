"""Offline retrieval evaluation on development tasks with separate reference labels."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .retrieval import RetrievalHit, retrieve


def _rank(hits: list[RetrievalHit], targets: set[str]) -> int | None:
    return next((rank for rank, hit in enumerate(hits, start=1) if hit.path in targets), None)


def evaluate_with_details(tasks_root: Path, k: int = 8) -> tuple[dict[str, dict[str, float]], list[dict]]:
    if k < 1:
        raise ValueError("k must be positive")
    methods = (("bm25", False, False), ("bm25_graph", True, False), ("issue_aware_graph", True, True))
    results: dict[str, list[tuple[float, float, float, int, int]]] = {name: [] for name, _, _ in methods}
    details: list[dict] = []
    for directory in sorted(tasks_root.iterdir()):
        if not directory.is_dir() or not all(
            (directory / name).exists() for name in ("task.json", "labels.json", "repo")
        ):
            continue
        task = json.loads((directory / "task.json").read_text(encoding="utf-8-sig"))
        targets = set(json.loads((directory / "labels.json").read_text(encoding="utf-8-sig"))["changed_files"])
        if not targets:
            continue
        row: dict = {"instance_id": task["instance_id"], "reference_files": sorted(targets)}
        for method, graph, issue_aware in methods:
            hits = retrieve(
                directory / "repo",
                task["base_commit"],
                task["problem_statement"],
                k,
                graph,
                issue_aware=issue_aware,
            ).hits
            first_rank = _rank(hits, targets)
            found = {hit.path for hit in hits} & targets
            results[method].append(
                (
                    len(found) / len(targets),
                    1 / first_rank if first_rank else 0.0,
                    float(first_rank is not None and first_rank <= 3),
                    sum(len(hit.snippet) for hit in hits),
                    sum(len(hit.snippet) for hit in hits[:3]),
                )
            )
            row[method] = {
                "first_correct_rank": first_rank,
                "top_hits": [
                    {"rank": rank, "path": hit.path, "symbol": hit.symbol, "line": hit.start_line, "reason": hit.reason}
                    for rank, hit in enumerate(hits, start=1)
                ],
            }
        details.append(row)
    summary = {
        method: {
            "tasks": len(values),
            f"recall@{k}": sum(hit for hit, _, _, _, _ in values) / len(values) if values else 0.0,
            f"mrr@{k}": sum(rr for _, rr, _, _, _ in values) / len(values) if values else 0.0,
            "hit@3": sum(hit3 for _, _, hit3, _, _ in values) / len(values) if values else 0.0,
            "mean_context_chars": sum(chars for _, _, _, chars, _ in values) / len(values) if values else 0.0,
            "mean_first3_chars": sum(chars for _, _, _, _, chars in values) / len(values) if values else 0.0,
        }
        for method, values in results.items()
    }
    return summary, details


def evaluate(tasks_root: Path, k: int = 8) -> dict[str, dict[str, float]]:
    return evaluate_with_details(tasks_root, k)[0]


def markdown_report(summary: dict[str, dict[str, float]], details: list[dict], k: int) -> str:
    lines = [
        "# B 模块：开发题逐题检索报告",
        "",
        "仅用于离线评估；参考文件来自 labels.json，不得输入 agent。排名按代码片段计算，空白表示未进 Top-K。",
        "",
        f"BM25 Hit@3: {summary['bm25']['hit@3']:.3f}；BM25+图 Hit@3: {summary['bm25_graph']['hit@3']:.3f}；题目线索+图 Hit@3: {summary['issue_aware_graph']['hit@3']:.3f}",
        f"BM25 Recall@{k}: {summary['bm25'][f'recall@{k}']:.3f}；BM25+图 Recall@{k}: {summary['bm25_graph'][f'recall@{k}']:.3f}；题目线索+图 Recall@{k}: {summary['issue_aware_graph'][f'recall@{k}']:.3f}",
        "",
        "| Issue | 参考修改文件 | BM25 | 加图 | 题目线索+图 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for row in details:
        before = row["bm25"]["first_correct_rank"]
        graph_rank = row["bm25_graph"]["first_correct_rank"]
        after = row["issue_aware_graph"]["first_correct_rank"]
        lines.append(
            f"| `{row['instance_id']}` | `{', '.join(row['reference_files'])}` | {before or '—'} | {graph_rank or '—'} | {after or '—'} |"
        )
    for row in details:
        lines.extend(["", f"## {row['instance_id']}", "", f"参考修改文件：`{', '.join(row['reference_files'])}`", ""])
        for method, title in (("bm25", "BM25"), ("bm25_graph", "BM25 + 图"), ("issue_aware_graph", "题目线索 + 图")):
            lines.extend(
                [f"### {title}", "", "| 排名 | 文件 | 符号 | 行号 | 入选原因 |", "| ---: | --- | --- | ---: | --- |"]
            )
            for hit in row[method]["top_hits"]:
                lines.append(
                    f"| {hit['rank']} | `{hit['path']}` | `{hit['symbol']}` | {hit['line']} | {hit['reason']} |"
                )
            lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks_root", type=Path)
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--details-output", type=Path, help="Write per-issue ranks for offline inspection only")
    parser.add_argument("--report-output", type=Path, help="Write a human-readable Markdown report")
    args = parser.parse_args()
    summary, details = evaluate_with_details(args.tasks_root, args.top_k)
    if args.details_output:
        args.details_output.parent.mkdir(parents=True, exist_ok=True)
        args.details_output.write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report_output:
        args.report_output.parent.mkdir(parents=True, exist_ok=True)
        args.report_output.write_text(markdown_report(summary, details, args.top_k), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
