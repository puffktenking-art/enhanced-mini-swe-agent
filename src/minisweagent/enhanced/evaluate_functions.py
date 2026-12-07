"""Offline function-level retrieval audit using reference PR locations."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

from .context_pack import context_page
from .retrieval import RepositoryIndex, Snippet, bm25_scores, issue_hint_scores, issue_location_scores, retrieve_variant


def matches(item: Snippet | dict, target: dict) -> bool:
    path = item.path if isinstance(item, Snippet) else item["path"]
    symbol = item.symbol if isinstance(item, Snippet) else item["symbol"]
    line = item.start_line if isinstance(item, Snippet) else item.get("line")
    return path == target["path"] and symbol == target["symbol"] and (
        "line" not in target or line == target["line"]
    )


def first_rank(items: list[Snippet] | list[dict], targets: list[dict]) -> int | None:
    return next((rank for rank, item in enumerate(items, 1) if any(matches(item, target) for target in targets)), None)


def evaluate(tasks_root: Path, labels_file: Path, embedding_files: list[Path]) -> tuple[list[dict], dict]:
    import tiktoken

    encoding = tiktoken.get_encoding("o200k_base")
    labels = json.loads(labels_file.read_text(encoding="utf-8"))
    embeddings = {
        row["issue"]: row
        for path in embedding_files
        for row in json.loads(path.read_text(encoding="utf-8"))["rows"]
    }
    rows = []
    for name, label in labels.items():
        directory = tasks_root / name
        task = json.loads((directory / "task.json").read_text(encoding="utf-8-sig"))
        index = RepositoryIndex.create(directory / "repo", task["base_commit"])
        targets = label["targets"]
        missing = [target for target in targets if not any(matches(s, target) for s in index.snippets)]
        if missing:
            raise ValueError(f"Targets absent from base-commit index for {name}: {missing}")
        bm25 = bm25_scores(index.snippets, task["problem_statement"])
        hints = issue_hint_scores(index.snippets, task["problem_statement"])
        locations = issue_location_scores(index.snippets, task["problem_statement"])
        candidates = sorted(
            range(len(index.snippets)),
            key=lambda i: (-(bm25[i] + hints[i] + locations[i]), index.snippets[i].path, index.snippets[i].start_line),
        )[:50]
        candidate_snippets = [index.snippets[i] for i in candidates]
        bm25_context = retrieve_variant(
            directory / "repo", task["base_commit"], task["problem_statement"], variant="bm25", index=index
        )
        context = retrieve_variant(directory / "repo", task["base_commit"], task["problem_statement"], index=index)
        hits = [asdict(hit) for hit in context.hits]
        first = context_page(context)
        rest = context_page(context, start=3, count=5)
        old_embed = embeddings.get(name)
        rows.append(
            {
                "issue": name,
                "targets": targets,
                "source": label["source"],
                "note": label.get("note", ""),
                "candidate_rank": first_rank(candidate_snippets, targets),
                "candidate_coverage": [any(matches(s, target) for s in candidate_snippets) for target in targets],
                "bm25_rank": first_rank([asdict(hit) for hit in bm25_context.hits], targets),
                "current_rank": first_rank(hits, targets),
                "old_embedding_rank": first_rank(old_embed["after"], targets) if old_embed else None,
                "first_page_chars": len(first.text),
                "expanded_chars": len(rest.text),
                "first_page_token_estimate": len(encoding.encode(first.text)),
                "expanded_token_estimate": len(encoding.encode(rest.text)),
                "hits": [{key: hit[key] for key in ("path", "symbol", "start_line", "reason")} for hit in hits],
            }
        )
    summary = {
        "tasks": len(rows),
        "candidate_hit_at_50": sum(row["candidate_rank"] is not None for row in rows),
        "bm25_function_hit_at_3": sum(row["bm25_rank"] is not None and row["bm25_rank"] <= 3 for row in rows),
        "bm25_function_hit_at_8": sum(row["bm25_rank"] is not None for row in rows),
        "function_hit_at_3": sum(row["current_rank"] is not None and row["current_rank"] <= 3 for row in rows),
        "function_hit_at_8": sum(row["current_rank"] is not None for row in rows),
        "old_embedding_function_hit_at_3": sum(
            row["old_embedding_rank"] is not None and row["old_embedding_rank"] <= 3 for row in rows
        ),
    }
    return rows, summary


def report(rows: list[dict], summary: dict) -> str:
    lines = [
        "# B 模块函数级检索审计",
        "",
        "参考目标来自原始修复 PR 的生产代码改动，只用于离线评分，不输入检索器或模型。",
        "候选排名表示进入 Embedding 前的 50 个候选；最终排名表示本轮无 Embedding 的前 8 个结果。",
        "旧 Embedding 排名来自之前保存的实验，在本轮索引改动前产生，仅供诊断，不作严格对照。",
        "",
        f"候选命中 {summary['candidate_hit_at_50']}/{summary['tasks']}；纯 BM25 函数 Hit@3 {summary['bm25_function_hit_at_3']}/{summary['tasks']}；题目线索+图函数 Hit@3 {summary['function_hit_at_3']}/{summary['tasks']}。",
        "",
        "| Issue | 参考位置 | 候选排名 | 纯 BM25 | 题目线索+图 | 旧 Embedding |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        target = ", ".join(f"{t['path']}::{t['symbol']}" for t in row["targets"])
        lines.append(
            f"| {row['issue']} | `{target}` | {row['candidate_rank'] or '—'} | {row['bm25_rank'] or '—'} | "
            f"{row['current_rank'] or '—'} | {row['old_embedding_rank'] or '—'} |"
        )
    for row in rows:
        lines.extend([
            "",
            f"## {row['issue']}",
            "",
            f"参考 PR：{row['source']}",
            f"候选覆盖（逐个目标）：{row['candidate_coverage']}。" + (f" {row['note']}" if row["note"] else ""),
            f"首次前三片段约 {row['first_page_token_estimate']} tokens；其余五片段约 {row['expanded_token_estimate']} tokens（本地 tokenizer 估算，接入模型后以 API usage 为准）。",
            "",
            "| 排名 | 文件 | 符号 | 行号 | 原因 |",
            "| ---: | --- | --- | ---: | --- |",
        ])
        for rank, hit in enumerate(row["hits"], 1):
            lines.append(
                f"| {rank} | `{hit['path']}` | `{hit['symbol']}` | {hit['start_line']} | {hit['reason']} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks_root", type=Path)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--embedding-results", type=Path, nargs="*", default=[])
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(args.output_dir / "tiktoken"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows, summary = evaluate(args.tasks_root, args.labels, args.embedding_results)
    (args.output_dir / "function-results.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (args.output_dir / "function-report.md").write_text(report(rows, summary), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
