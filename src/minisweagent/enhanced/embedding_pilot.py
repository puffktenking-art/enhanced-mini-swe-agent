"""Small, budgeted embedding experiment on local SWE-bench development tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import tiktoken
from dotenv import load_dotenv
from openai import OpenAI

from .feedback import from_test_failure
from .retrieval import RetrievalHit, retrieve

MODEL = "text-embedding-3-small"
PRICE_PER_MILLION = 0.02
TASKS = (
    "pydicom__pydicom-1694",
    "pydicom__pydicom-1256",
    "pylint-dev__astroid-1196",
    "pylint-dev__astroid-1333",
    "pylint-dev__astroid-1978",
)


class BudgetedEmbedder:
    def __init__(self, cache_dir: Path, max_cost: float):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_cost = max_cost
        self.encoding = tiktoken.encoding_for_model(MODEL)
        self.client = OpenAI(max_retries=2, timeout=40)
        self.tokens = 0
        self.requests = 0
        self.hits = 0

    def __call__(self, texts: list[str]) -> list[list[float]]:
        limited = [self.encoding.decode(self.encoding.encode(text)[:1000]) for text in texts]
        keys = [hashlib.sha256(f"{MODEL}\0{text}".encode()).hexdigest() for text in limited]
        vectors: dict[str, list[float]] = {}
        missing: dict[str, str] = {}
        for key, text in zip(keys, limited):
            path = self.cache_dir / f"{key}.json"
            if path.exists():
                vectors[key] = json.loads(path.read_text(encoding="utf-8"))
                self.hits += 1
            else:
                missing[key] = text
        if missing:
            estimate = sum(len(self.encoding.encode(text)) for text in missing.values())
            if (self.tokens + estimate) * PRICE_PER_MILLION / 1_000_000 > self.max_cost:
                raise RuntimeError("Embedding cost budget would be exceeded before the next request")
            items = list(missing.items())
            for offset in range(0, len(items), 16):
                batch = items[offset : offset + 16]
                response = self.client.embeddings.create(model=MODEL, input=[text for _, text in batch])
                self.requests += 1
                self.tokens += response.usage.total_tokens
                for item in response.data:
                    key = batch[item.index][0]
                    vectors[key] = item.embedding
                    (self.cache_dir / f"{key}.json").write_text(json.dumps(item.embedding), encoding="utf-8")
        return [vectors[key] for key in keys]


def rank(hits: list[RetrievalHit], files: set[str], symbol: str | None = None) -> int | None:
    return next(
        (
            i
            for i, hit in enumerate(hits, 1)
            if hit.path in files and (symbol is None or hit.symbol == symbol)
        ),
        None,
    )


def show_hit(hit: dict | None) -> str:
    return f"`{hit['path']}:{hit['line']} {hit['symbol']}`" if hit else "—"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--max-cost", type=float, default=0.05)
    parser.add_argument("--tasks", nargs="*", default=TASKS)
    args = parser.parse_args()
    tokenizer_cache = args.cache_dir / "tiktoken"
    tokenizer_cache.mkdir(parents=True, exist_ok=True)
    os.environ["TIKTOKEN_CACHE_DIR"] = str(tokenizer_cache)
    load_dotenv(args.env_file, override=False)
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("OPENAI_API_KEY is not configured")
    embed = BudgetedEmbedder(args.cache_dir, args.max_cost)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in args.tasks:
        directory = args.tasks_root / name
        task = json.loads((directory / "task.json").read_text(encoding="utf-8-sig"))
        files = set(json.loads((directory / "labels.json").read_text(encoding="utf-8-sig"))["changed_files"])
        started = time.monotonic()
        plain = retrieve(directory / "repo", task["base_commit"], task["problem_statement"], 8).hits
        semantic = retrieve(directory / "repo", task["base_commit"], task["problem_statement"], 8, embed=embed).hits
        rows.append(
            {
                "issue": name,
                "reference_files": sorted(files),
                "before_file_rank": rank(plain, files),
                "after_file_rank": rank(semantic, files),
                "before_function_rank": rank(plain, files, "Dataset.to_json_dict") if name.endswith("1694") else None,
                "after_function_rank": rank(semantic, files, "Dataset.to_json_dict") if name.endswith("1694") else None,
                "before": [{"path": h.path, "symbol": h.symbol, "line": h.start_line} for h in plain],
                "after": [{"path": h.path, "symbol": h.symbol, "line": h.start_line} for h in semantic],
                "seconds": round(time.monotonic() - started, 2),
                "cumulative_embedding_tokens": embed.tokens,
                "cumulative_embedding_requests": embed.requests,
            }
        )
        if name == "pydicom__pydicom-1694":
            traceback = task["problem_statement"].split("Traceback:", 1)[-1]
            feedback = from_test_failure(task["problem_statement"], "to_json_dict", traceback)
            replay_plain = retrieve(
                directory / "repo", task["base_commit"], task["problem_statement"], 8, feedback=feedback
            ).hits
            replay_embed = retrieve(
                directory / "repo", task["base_commit"], task["problem_statement"], 8, feedback=feedback, embed=embed
            ).hits
            rows[-1]["failure_replay"] = {
                "source": "Traceback included in the public issue; no new test was executed",
                "paths_extracted": list(feedback.paths),
                "before_function_rank": rank(replay_plain, files, "Dataset.to_json_dict"),
                "after_function_rank": rank(replay_embed, files, "Dataset.to_json_dict"),
                "before": [{"path": h.path, "symbol": h.symbol, "line": h.start_line} for h in replay_plain],
                "after": [{"path": h.path, "symbol": h.symbol, "line": h.start_line} for h in replay_embed],
            }
        print(f"{name}: file {rows[-1]['before_file_rank']} -> {rows[-1]['after_file_rank']}; "
              f"embedding tokens {embed.tokens}", flush=True)
    result = {
        "model": MODEL,
        "embedding_tokens": embed.tokens,
        "embedding_requests": embed.requests,
        "cache_hits": embed.hits,
        "estimated_usd": round(embed.tokens * PRICE_PER_MILLION / 1_000_000, 6),
        "rows": rows,
    }
    (args.output_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# B 模块 Embedding 小试验", "", "参考文件只用于离线评分。函数排名仅对 pydicom-1694 的 Dataset.to_json_dict 作人工核对。", "", "| Issue | 原文件排名 | 加 Embedding 后 |", "| --- | ---: | ---: |"]
    for row in rows:
        lines.append(f"| {row['issue']} | {row['before_file_rank'] or '—'} | {row['after_file_rank'] or '—'} |")
    lines.extend(["", f"Embedding API: {embed.requests} 次请求，{embed.tokens} tokens，约 ${result['estimated_usd']}；缓存命中 {embed.hits} 次。", ""])
    for row in rows:
        lines.extend([f"## {row['issue']}", "", "| 排名 | 原方法 | 加 Embedding |", "| ---: | --- | --- |"])
        for i in range(8):
            before = row["before"][i] if i < len(row["before"]) else None
            after = row["after"][i] if i < len(row["after"]) else None
            lines.append(f"| {i + 1} | {show_hit(before)} | {show_hit(after)} |")
        lines.append("")
        if "failure_replay" in row:
            replay = row["failure_replay"]
            lines.extend([
                "失败线索回放：使用题目中已有的 Traceback，没有运行新测试。",
                f"目标函数排名：原方法 {replay['before_function_rank'] or '—'}；加 Embedding {replay['after_function_rank'] or '—'}。",
                "",
            ])
    (args.output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
