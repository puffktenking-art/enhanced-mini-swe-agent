"""Replay saved V1 contexts and check lossless coverage and local token estimates."""

import json
import os
from dataclasses import asdict
from pathlib import Path

import tiktoken

from minisweagent.enhanced.repository.retrieval import RepoContext, RetrievalHit
from minisweagent.enhanced.repository.shared_context import render_full_context

root = Path("D:/projects/nlp")
os.environ["TIKTOKEN_CACHE_DIR"] = str(root / "reports/function-audit/tiktoken")
encoding = tiktoken.get_encoding("o200k_base")
source_run = root / "bench/runs/b42-v1-ten-250-20261211"
output = root / "reports/v1-context-dedup-20261212"
output.mkdir(parents=True, exist_ok=True)
labels = json.loads((root / "mini-swe-agent/tests/enhanced/data/function-targets.json").read_text(encoding="utf-8"))
rows = []
for path in sorted(source_run.glob("*/b42/trajectory.json")):
    name = path.parent.parent.name
    record = json.loads(path.read_text(encoding="utf-8"))["info"]["b42"]
    original = record["context"]
    context = RepoContext(**{**original, "hits": [RetrievalHit(**h) for h in original["hits"]]})
    assert asdict(context) == original
    before, _ = render_full_context(context)
    assert before == record["injected_text"]
    text, stats = render_full_context(context, deduplicate=True)
    packed = json.loads(text)
    blocks = {b["id"]: b for b in packed.get("source_blocks", [])}
    reconstructed = []
    for old, hit in zip(original["hits"], packed["hits"]):
        if "code_ref" in hit:
            block = blocks[hit["code_ref"]]
            assert block["path"] == hit["path"]
            snippet = "\n".join(block["snippet"].split("\n")[hit["start_line"] - block["start_line"]:
                                                                 hit["end_line"] - block["start_line"] + 1])
        else:
            snippet = hit["snippet"]
        restored = {k: v for k, v in hit.items() if k != "code_ref"} | {"snippet": snippet}
        assert restored == old
        reconstructed.append(restored)
    assert len(reconstructed) == len(original["hits"])
    for key in original.keys() - {"hits"}:
        assert packed[key] == original[key]
    target_rank = next((i for i, h in enumerate(reconstructed, 1) if any(
        h["path"] == t["path"] and h["symbol"] == t["symbol"] and
        ("line" not in t or h["start_line"] == t["line"]) for t in labels[name]["targets"])), None)
    before_tokens, after_tokens = len(encoding.encode(before)), len(encoding.encode(text))
    assert after_tokens <= before_tokens
    (output / f"{name}.before.json").write_text(before, encoding="utf-8")
    (output / f"{name}.after.json").write_text(text, encoding="utf-8")
    rows.append({"issue": name, **stats, "original_tokens": before_tokens, "rendered_tokens": after_tokens,
                 "rank_before_and_after": target_rank, "all_candidates_exactly_reconstructable": True})
summary = {"tasks": len(rows), "packing_applied": sum(r["applied"] for r in rows),
           "original_chars": sum(r["original_chars"] for r in rows),
           "rendered_chars": sum(r["rendered_chars"] for r in rows),
           "original_tokens": sum(r["original_tokens"] for r in rows),
           "rendered_tokens": sum(r["rendered_tokens"] for r in rows),
           "hit_at_8": sum(r["rank_before_and_after"] is not None for r in rows),
           "hit_at_3": sum(r["rank_before_and_after"] is not None and r["rank_before_and_after"] <= 3 for r in rows)}
assert summary["tasks"] == 10
lines = ["# V1上下文去重：十题离线回放", "",
         "输入是已保存运行中的真实V1上下文，未重新检索、未调用模型或Embedding API。",
         "技术：同文件同行号的重叠代码合并为共享源码块，每个候选保留原始排名、符号、分数、原因和行范围，通过code_ref引用。",
         "不跨文件去重、不按文本相似度删段、不做摘要、不丢注释或缩进，不改变Top-8候选和图关系。存在冲突、范围不匹配、没有重叠、新JSON不更短或估算tokens不更少时，回退到原JSON。只使用D盘已有本地tokenizer缓存，缓存不可用也回退。", "",
         f"十题中{summary['packing_applied']}题实际采用共享块。原始代码和所有候选均逐字重构验证通过；Hit@8保持{summary['hit_at_8']}/10，Hit@3保持{summary['hit_at_3']}/10。",
         f"初始上下文字符：{summary['original_chars']}→{summary['rendered_chars']}；本地o200k_base估算tokens：{summary['original_tokens']}→{summary['rendered_tokens']}。",
         "tokens是初始检索文字的本地编码估算，不是整个修复过程的实际API usage；只有在线对照才能确认费用、调用次数和修复率的变化。", "",
         "| 题目 | 实际去重 | 原字符 | 新字符 | 原估算tokens | 新估算tokens | 参考目标排名（不变） |",
         "|---|---|---:|---:|---:|---:|---:|"]
for r in rows:
    lines.append(f"| {r['issue']} | {'是' if r['applied'] else '否：'+r['reason']} | {r['original_chars']} | "
                 f"{r['rendered_chars']} | {r['original_tokens']} | {r['rendered_tokens']} | {r['rank_before_and_after'] or '未命中'} |")
lines += ["", "## 使用方式与结论边界", "",
          "旧入口默认仍不去重；新开关为-DeduplicateContext，实验设置记录deduplicate_context=true。这样可以保持旧实验可复现。",
          "只测4.2去重时：run-b42-stage2-250.ps1 -Arm b42 -Variant issue_graph -DeduplicateContext，保持4.6关闭，以免混淆两种改动。",
          "如后续需要组合4.6，可给run-mini-b42-b46-v1.ps1加-DeduplicateContext，初始及失败重搜都采用同一编码。",
          "我们已验证这十题没有源码、排名或图关系损失，估算tokens也没有增加；但表示形式变了，模型阅读共享引用的效果仍需小规模配对实验，不能保证端到端修复率一定不下降。没有自动重跑十题。",
          "每题.before.json与.after.json可并排打开查看；完整原始上下文始终另存于轨迹info.b42.context，实际发送文字位于info.b42.injected_text。",
          "新的info.b42.context_packing记录是否真的采用去重及长度；如果requested=true但applied=false，表示已检查并回退，并非去重没有接上。"]
(output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(output / "audit.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary))
print(output)
