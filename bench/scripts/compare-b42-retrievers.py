"""Compare retrieval variants offline with identical file and symbol labels."""

import argparse
import csv
import hashlib
import json
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from minisweagent.enhanced.repository import retrieval


def target_match(hit, target):
    return (hit.path == target["path"] and hit.symbol == target["symbol"]
            and ("line" not in target or hit.start_line == target["line"]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variants", nargs="+", default=["bm25", "bm25_graph", "issue_graph", "issue_graph_v2"])
    args = parser.parse_args()
    source_hash = hashlib.sha256(Path(retrieval.__file__).read_bytes()).hexdigest()
    root = Path("D:/projects/nlp")
    manifest = json.loads((root / "bench/scripts/lite-dev-10.json").read_text(encoding="utf-8"))
    labels = json.loads((root / "mini-swe-agent/tests/enhanced/data/function-targets.json").read_text(encoding="utf-8"))
    args.output.mkdir(parents=True, exist_ok=False)
    rows, details = [], []
    started = time.monotonic()
    for item in manifest:
        repo = Path(item["repo"])
        task = json.loads(Path(item["task"]).read_text(encoding="utf-8-sig"))
        head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], text=True).strip()
        if head != task["base_commit"] or dirty:
            raise ValueError(f"Expected clean base commit: {item['instance_id']}")
        index = retrieval.RepositoryIndex.create(repo, head)
        # Gold labels are consumed only after retrieval, never passed to the retriever.
        contexts = {v: retrieval.retrieve_variant(repo, head, task["problem_statement"], variant=v, index=index)
                    for v in args.variants}
        targets = labels[item["instance_id"]]["targets"]
        files = set(json.loads((Path(item["task"]).parent / "labels.json").read_text(encoding="utf-8-sig"))["changed_files"])
        for variant, context in contexts.items():
            first = next((i for i, hit in enumerate(context.hits, 1)
                          if any(target_match(hit, t) for t in targets)), None)
            rows.append({"issue": item["instance_id"], "variant": variant,
                         "function_rank": first,
                         "function_hit_at_3": int(first is not None and first <= 3),
                         "function_hit_at_8": int(first is not None),
                         "file_hit_at_8": int(any(h.path in files for h in context.hits)),
                         "file_recall_at_8": len({h.path for h in context.hits} & files) / len(files),
                         "target_coverage": sum(any(target_match(h, t) for h in context.hits) for t in targets) / len(targets),
                         "context_chars": len(json.dumps(asdict(context), ensure_ascii=False, indent=2))})
        details.append({"issue": item["instance_id"], "base_commit": head, "targets": targets,
                        "contexts": {v: asdict(c) for v, c in contexts.items()}})
        print(item["instance_id"], {r["variant"]: r["function_rank"] for r in rows if r["issue"] == item["instance_id"]}, flush=True)
    summary = {}
    for v in args.variants:
        group = [r for r in rows if r["variant"] == v]
        summary[v] = {key: sum(r[key] for r in group) for key in ("function_hit_at_3", "function_hit_at_8", "file_hit_at_8")}
        summary[v].update(tasks=len(group), mean_file_recall_at_8=sum(r["file_recall_at_8"] for r in group) / len(group),
                          mean_context_chars=round(sum(r["context_chars"] for r in group) / len(group)))
    provenance = {"seconds": round(time.monotonic() - started, 2),
                  "retrieval_source_sha256": source_hash,
                  "paid_api_calls": 0, "dataset": "existing ten development tasks"}
    (args.output / "results.json").write_text(json.dumps({"summary": summary, "provenance": provenance,
                                                          "rows": rows, "details": details}, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.output / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ["# 同题同指标的 4.2 版本对比", "", "十道已有开发题；参考标签仅离线评分，无 API 调用。",
             "函数级匹配包含类和模块目标，按路径、符号和必要时行号严格匹配。标签沿用现有标注。",
             "文件 Hit@8 表示至少一个参考文件进入前八；文件 Recall@8 是每题参考文件覆盖率的平均值。",
             "这些题已经用于开发调试，不是独立测试集；不能据此声称最终修复率提升。", "",
             "| 版本 | 文件 Hit@8 | 文件 Recall@8 | 函数/符号 Hit@8 | 函数/符号 Hit@3 | 平均上下文字符 |",
             "|---|---:|---:|---:|---:|---:|"]
    for v, s in summary.items():
        lines.append(f"| {v} | {s['file_hit_at_8']}/{s['tasks']} | {s['mean_file_recall_at_8']:.2f} | "
                     f"{s['function_hit_at_8']}/{s['tasks']} | {s['function_hit_at_3']}/{s['tasks']} | {s['mean_context_chars']} |")
    lines += ["", "| 题号 | " + " | ".join(args.variants) + " |", "|---|" + "---:|" * len(args.variants)]
    for item in manifest:
        ranks = [next(r["function_rank"] for r in rows if r["issue"] == item["instance_id"] and r["variant"] == v) for v in args.variants]
        lines.append("| " + item["instance_id"] + " | " + " | ".join(str(r) if r else "未命中" for r in ranks) + " |")
    lines += ["", "逐题表数字为首个参考目标在八个候选中的排名，不是修复成功数。", "",
              "原始候选、路径、分数和入选原因均保存在 results.json；comparison.csv 可用 Excel 打开。"]
    (args.output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
