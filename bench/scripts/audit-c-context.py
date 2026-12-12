"""Check saved V1 rankings and excerpts against the new C-facing context."""

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

import tiktoken

from minisweagent.enhanced.repository.c_context import build_c_context, render_c_context
from minisweagent.enhanced.repository.retrieval import RepoContext, RetrievalHit

root = Path("D:/projects/nlp")
os.environ["TIKTOKEN_CACHE_DIR"] = str(root / "reports/function-audit/tiktoken")
encoding = tiktoken.get_encoding("o200k_base")
items = json.loads((root / "bench/scripts/lite-dev-10.json").read_text(encoding="utf-8"))
labels = json.loads((root / "mini-swe-agent/tests/enhanced/data/function-targets.json").read_text(encoding="utf-8"))
output = root / "reports/v1-c-context-20261212"
output.mkdir(parents=True, exist_ok=True)
rows = []


def restore(payload, ref):
    if "inline_text" in ref:
        return ref["inline_text"]
    block = next(b for b in payload["source_blocks"] if b["id"] == ref["block_id"])
    assert block["path"] == ref["path"]
    return "\n".join(block["text"].split("\n")[ref["start_line"] - block["start_line"]:
                                                   ref["end_line"] - block["start_line"] + 1])


for item in items:
    name = item["instance_id"]
    trajectory = root / "bench/runs/b42-v1-ten-250-20261211" / name / "b42/trajectory.json"
    record = json.loads(trajectory.read_text(encoding="utf-8"))["info"]["b42"]
    saved = record["context"]
    context = RepoContext(**{**saved, "hits": [RetrievalHit(**hit) for hit in saved["hits"]]})
    before = asdict(context)
    payload = build_c_context(context, Path(item["repo"]))
    assert asdict(context) == before == saved
    assert len(context.hits) == len(payload["ranked_candidates"])
    decorations, expansions = 0, 0
    for rank, (hit, candidate) in enumerate(zip(context.hits, payload["ranked_candidates"]), 1):
        assert candidate["rank"] == rank
        assert {k: candidate[k] for k in ("path", "symbol", "start_line", "end_line", "score", "reason")} == {
            k: asdict(hit)[k] for k in ("path", "symbol", "start_line", "end_line", "score", "reason")}
        assert restore(payload, candidate["retrieved_code"]) == hit.snippet
        definition = candidate["definition"]
        if "shown_code" in definition:
            ref = definition["shown_code"]
            source = (Path(item["repo"]) / hit.path).read_text(encoding="utf-8").splitlines()
            assert restore(payload, ref) == "\n".join(source[ref["start_line"] - 1:ref["end_line"]])
            if definition["complete"]:
                assert ref["start_line"] == definition["start_line"] and ref["end_line"] == definition["end_line"]
            else:
                assert definition["not_shown"]
            decorations += len(definition["decorators"])
            expansions += int(ref["end_line"] > hit.end_line or ref["start_line"] < hit.start_line)
    target_rank = next((i for i, h in enumerate(payload["ranked_candidates"], 1) if any(
        h["path"] == t["path"] and h["symbol"] == t["symbol"] and
        ("line" not in t or h["start_line"] == t["line"]) for t in labels[name]["targets"])), None)
    text = render_c_context(payload)
    assert all(block["text"] in text for block in payload["source_blocks"])
    (output / f"{name}.archive.json").write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / f"{name}.c-context.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / f"{name}.prompt.txt").write_text(text, encoding="utf-8")
    rows.append({"issue": name, "candidates": len(context.hits), "rank": target_rank,
                 "original_tokens": len(encoding.encode(record["injected_text"])),
                 "new_tokens": len(encoding.encode(text)), "expanded_definitions": expansions,
                 "decorators": decorations, "old_calls": len(context.calls), "new_direct_calls": len(payload["direct_calls"]),
                 "old_relations": len(context.relations), "new_relations": len(payload["relations"]),
                 "all_original_excerpts_preserved": True})
summary = {"tasks": len(rows), "candidates": sum(r["candidates"] for r in rows),
           "hit_at_8": sum(r["rank"] is not None for r in rows),
           "hit_at_3": sum(r["rank"] is not None and r["rank"] <= 3 for r in rows),
           "original_tokens": sum(r["original_tokens"] for r in rows), "new_tokens": sum(r["new_tokens"] for r in rows),
           "old_calls": sum(r["old_calls"] for r in rows), "new_direct_calls": sum(r["new_direct_calls"] for r in rows),
           "expanded_definitions": sum(r["expanded_definitions"] for r in rows),
           "retriever_sha256": hashlib.sha256((root / "mini-swe-agent/src/minisweagent/enhanced/repository/retrieval.py").read_bytes()).hexdigest()}
lines = ["# V1交给C的上下文：信息覆盖验证", "",
         "仅回放保存的十题真实V1候选；没有重排、补入排名候选、调用API或启动正式修复。",
         f"{summary['tasks']}题、{summary['candidates']}个候选逐条验证：排名、路径、符号、分数、原因及原始片段全部保持；Hit@8仍{summary['hit_at_8']}/10，Hit@3仍{summary['hit_at_3']}/10。",
         "无损边界：原候选代码和元数据均可精确还原，完整原始调用/图/错误记录另存archive.json；交给C的图是有意筛选的版本，不宣称所有图信息仍发送给C。",
         f"本地o200k_base估算：初始上下文总tokens {summary['original_tokens']}→{summary['new_tokens']}。不是API usage或修复率；结构化补充在个别题也可能变长，下面逐题报告。",
         "完整补齐不适合任意大函数：函数最多补到400行，类保持已有片段并补类头；真实边界、complete和not_shown明确标注，不能把部分代码误认为完整定义。", "",
         "| 题目 | 候选 | 参考排名（不变） | 原tokens | 新tokens | 扩展定义数 | 原调用条数 | 当前直接调用 |",
         "|---|---:|---:|---:|---:|---:|---:|---:|"]
for r in rows:
    lines.append(f"| {r['issue']} | {r['candidates']} | {r['rank'] or '未命中'} | {r['original_tokens']} | "
                 f"{r['new_tokens']} | {r['expanded_definitions']} | {r['old_calls']} | {r['new_direct_calls']} |")
lines += ["", "## 额外验证", "",
          "自动测试覆盖classmethod/property.setter、函数尾部补齐、类头、直接import与全局设置、未知调用筛除、长定义缺失范围、源码版本冲突标记，以及AST失败仍提供当前错误行窗口。",
          "4.6连接测试从实际SyntaxError出发，确认没有把失败文件塞入V1排名，而是额外将当前源代码窗口发给模型；这些测试不用隐藏参考补丁。",
          "源码本身不丢，不代表模型修复率一定提高；需要与同预算V1配对。先不同时开启4.6或旧去重开关，以免混淆变量。当前没有发起付费实验。"]
(output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(output / "audit.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary))
print(output)
