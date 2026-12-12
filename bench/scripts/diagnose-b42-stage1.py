"""Offline BM25 versus BM25+import-graph audit. No model or Docker calls."""

import argparse
import csv
import json
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from minisweagent.enhanced.repository.retrieval import RepositoryIndex, bm25_scores, retrieve_variant


def matches(hit, target):
    return (hit.path == target["path"] and hit.symbol == target["symbol"]
            and ("line" not in target or hit.start_line == target["line"]))


def rank(hits, targets):
    return next((i for i, hit in enumerate(hits, 1) if any(matches(hit, t) for t in targets)), None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path("D:/projects/nlp")
    items = json.loads((root / "bench/scripts/lite-dev-10.json").read_text(encoding="utf-8"))
    labels_path = root / "mini-swe-agent/tests/enhanced/data/function-targets.json"
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    args.output.mkdir(parents=True, exist_ok=False)
    rows, details = [], []
    started = time.monotonic()
    for item in items:
        repo = Path(item["repo"])
        task = json.loads(Path(item["task"]).read_text(encoding="utf-8-sig"))
        head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], text=True).strip()
        if head != task["base_commit"] or dirty:
            raise ValueError(f"Expected a clean base checkout: {item['instance_id']}")
        index = RepositoryIndex.create(repo, head)
        # Retrieval sees the issue and base checkout only; labels are used below for scoring.
        contexts = {variant: retrieve_variant(repo, head, task["problem_statement"],
                    variant=variant, top_k=8, index=index) for variant in ("bm25", "bm25_graph")}
        scores = bm25_scores(index.snippets, task["problem_statement"])
        ordered = sorted(range(len(scores)), key=lambda i: (-scores[i], index.snippets[i].path,
                                                           index.snippets[i].start_line))
        raw_hits = [index.snippets[i] for i in ordered if scores[i] > 0]
        label = labels[item["instance_id"]]
        targets = label["targets"]
        base, graph = contexts["bm25"], contexts["bm25_graph"]
        b, g = rank(base.hits, targets), rank(graph.hits, targets)
        indexed = [any(matches(s, t) for s in index.snippets) for t in targets]
        covered = [any(matches(s, t) for s in graph.hits) for t in targets]
        graph_hits = [h for h in graph.hits if h.reason == "import graph"]
        overlap_total = sum(h.end_line - h.start_line + 1 for h in graph.hits)
        unique_lines = {(h.path, line) for h in graph.hits for line in range(h.start_line, h.end_line + 1)}
        if b and not g:
            conclusion = "图扩展挤掉了原本命中的目标"
        elif g and not b:
            conclusion = "图扩展补入了目标"
        elif g:
            conclusion = "两方案均命中；图未新增目标命中"
        elif not all(indexed):
            conclusion = "部分参考目标未进入索引，先核对分段/标签"
        else:
            conclusion = "目标已被索引，但两方案前8均未命中"
        payload = json.dumps(asdict(graph), ensure_ascii=False, indent=2)
        target_rows = [{**t, "indexed": indexed[i], "raw_bm25_rank": rank(raw_hits, [t]),
                        "bm25_rank": rank(base.hits, [t]), "graph_rank": rank(graph.hits, [t])}
                       for i, t in enumerate(targets)]
        row = {"题号": item["instance_id"], "参考目标": "; ".join(t["symbol"] for t in targets),
               "BM25完整排名": rank(raw_hits, targets), "BM25前8排名": b, "BM25图前8排名": g,
               "目标覆盖": f"{sum(covered)}/{len(targets)}", "图补充数": len(graph_hits),
               "图补充命中目标数": sum(any(matches(h, t) for t in targets) for h in graph_hits),
               "完整上下文字符": len(payload),
               "重复代码行比例": round(1 - len(unique_lines) / max(1, overlap_total), 3),
               "AST解析失败文件数": len(index.errors), "诊断": conclusion}
        rows.append(row)
        details.append({"instance_id": item["instance_id"], "base_commit": head, "targets": target_rows,
                        "label_source": label["source"], "label_note": label.get("note", ""),
                        "parse_errors": index.errors, "contexts": {v: asdict(c) for v, c in contexts.items()}})
        print(f"{item['instance_id']}: BM25={b}, graph={g}, chars={len(payload)}", flush=True)
    summary = {"tasks": len(rows), "seconds": round(time.monotonic() - started, 2),
               "bm25_hit_at_8": sum(r["BM25前8排名"] is not None for r in rows),
               "graph_hit_at_8": sum(r["BM25图前8排名"] is not None for r in rows),
               "graph_hit_at_3": sum(r["BM25图前8排名"] is not None and r["BM25图前8排名"] <= 3 for r in rows)}
    with (args.output / "逐题诊断.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "diagnosis.json").write_text(json.dumps({"summary": summary, "rows": rows, "details": details},
                                                          ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 阶段一：独立4.2逐题诊断", "", "仅离线检索；未调用模型/API或Docker，未修改检索算法。",
             "参考目标沿用已有 function-targets.json；它们是参考补丁位置，不是唯一可行修复位置。",
             "包含函数、类和模块级目标；命中按路径+符号（必要时行号）严格匹配，类中恰好包含函数代码不算严格函数命中。",
             "Hit@8 指至少一个参考目标进入前8；多目标题另看目标覆盖。标签只在检索后评分。",
             "当前模块用AST分段，import图扩展候选；调用关系虽输出但不参与排序。",
             "完整上下文字符按 full_context 的JSON计算，不等于tokens；重复比例按相同文件行号重复覆盖计算。",
             "图候选有助理解但没命中参考目标，并不自动等于无用。标签来源尚未在本轮重新人工审核。", "",
             f"BM25 Hit@8：{summary['bm25_hit_at_8']}/10；BM25+图 Hit@8：{summary['graph_hit_at_8']}/10；"
             f"BM25+图 Hit@3：{summary['graph_hit_at_3']}/10；运行 {summary['seconds']} 秒。", "",
             "| 题号 | BM25前8排名 | 加图前8排名 | 目标覆盖 | 图补充数 | 上下文字符 | 诊断 |",
             "|---|---:|---:|---|---:|---:|---|"]
    for r in rows:
        lines.append(f"| {r['题号']} | {r['BM25前8排名'] or '未命中'} | {r['BM25图前8排名'] or '未命中'} | "
                     f"{r['目标覆盖']} | {r['图补充数']} | {r['完整上下文字符']} | {r['诊断']} |")
    for d in details:
        lines.extend(["", f"## {d['instance_id']}", "", f"标签来源：{d['label_source']}", d["label_note"],
                      "", "参考目标："])
        for t in d["targets"]:
            lines.append(f"- `{t['path']}::{t['symbol']}`：索引中存在={t['indexed']}，"
                         f"BM25完整排名={t['raw_bm25_rank']}，BM25前8={t['bm25_rank']}，加图前8={t['graph_rank']}。")
        lines.extend(["", "| 实际输入排名 | 代码位置 | 行号 | 来源 |", "|---:|---|---|---|"])
        for i, h in enumerate(d["contexts"]["bm25_graph"]["hits"], 1):
            lines.append(f"| {i} | `{h['path']}::{h['symbol']}` | {h['start_line']}-{h['end_line']} | {h['reason']} |")
    (args.output / "诊断报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
