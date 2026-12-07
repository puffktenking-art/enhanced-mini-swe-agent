"""Draw the ranked files and import edges already present in a 4.2 result."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from .retrieval import tokens


def render_retrieval(result: dict, query: str = "") -> str:
    hits = result["hits"]
    if not hits:
        raise ValueError("retrieval result has no hits")
    grouped: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for rank, hit in enumerate(hits, 1):
        grouped[hit["path"]].append((rank, hit))
    paths = list(grouped)
    node_id = {path: f"f{n}" for n, path in enumerate(paths)}
    lines = [
        "# 4.2 检索结果图",
        "",
        f"仓库版本：`{result['revision']}`。节点是返回给 agent 的候选文件；括号内为片段排名。",
        "箭头 `A → B` 表示代码中 A import B；箭头不是因果关系，也不能证明 bug 在 B。",
        "",
        "```mermaid",
        "flowchart LR",
    ]
    for path in paths:
        ranks = ",".join(str(rank) for rank, _ in grouped[path])
        label = f"#{ranks} {path}".replace('"', "'")
        lines.append(f'    {node_id[path]}["{label}"]')
    edges = sorted(
        {(source, target) for source, target in result["relations"] if source in node_id and target in node_id}
    )
    lines.extend(f"    {node_id[source]} --> {node_id[target]}" for source, target in edges)
    for path in paths:
        reasons = {hit["reason"] for _, hit in grouped[path]}
        fill, stroke = ("#dcfce7", "#15803d") if "import graph" in reasons else ("#dbeafe", "#2563eb")
        lines.append(f"    style {node_id[path]} fill:{fill},stroke:{stroke},stroke-width:2px")
    lines.extend(
        [
            "```",
            "",
            "蓝色：BM25 等初始检索；绿色：至少一个片段由 import 图补入。",
            "一个文件可以有多个排名，因为系统按函数或类切片，而非只给每个文件一个位置。",
            "",
            "## 每个片段实际提供了什么",
            "",
            "| 排名 | 文件 | 片段符号 | 起始行 | 入选原因 | 分数 |",
            "| ---: | --- | --- | ---: | --- | ---: |",
        ]
    )
    for rank, hit in enumerate(hits, 1):
        lines.append(
            f"| {rank} | `{hit['path']}` | `{hit['symbol']}` | {hit['start_line']} | {hit['reason']} | {hit['score']:.2f} |"
        )
    lines.extend(
        [
            "",
            "分数只用于当前题的相对排序，不是文件有 bug 的概率。",
            "命中相关文件也不保证片段包含真正出错的函数；还需检查 `snippet` 和运行测试。",
            "",
        ]
    )
    if query:
        excluded = {"the", "and", "for", "with", "from", "self", "return", "file", "line", "this", "that"}
        issue_terms = [term for term in dict.fromkeys(tokens(query)) if term not in excluded and len(term) > 2]
        lines.extend(
            [
                "## 题目中的哪些词出现在候选片段里",
                "",
                "这是文本重合线索，不能证明理解了错误原因。",
                "",
                "| 排名 | 共同出现的词（最多 8 个） |",
                "| ---: | --- |",
            ]
        )
        for rank, hit in enumerate(hits, 1):
            candidate_terms = set(tokens(f"{hit['path']} {hit['symbol']} {hit['snippet']}"))
            overlap = [term for term in issue_terms if term in candidate_terms][:8]
            lines.append(f"| {rank} | {', '.join(overlap) or '无直接词重合'} |")
        lines.append("")
    lines.extend(
        [
            "## AST 提取的候选符号结构",
            "",
            "这里只画返回的候选片段：文件 → 类或函数 → 方法；它不是完整语法树。",
            "",
            "```mermaid",
            "flowchart LR",
        ]
    )
    edges: set[tuple[str, str]] = set()
    defined: set[str] = set()

    def add_node(node_id: str, label: str) -> None:
        if node_id not in defined:
            lines.append(f'    {node_id}["{label}"]')
            defined.add(node_id)

    for number, path in enumerate(paths):
        file_id = f"a{number}"
        add_node(file_id, path)
        class_names = {hit["symbol"].split(".", 1)[0] for _, hit in grouped[path] if "." in hit["symbol"]}
        for _, hit in grouped[path]:
            symbol = hit["symbol"]
            if "." in symbol:
                parent, method = symbol.split(".", 1)
                class_id = f"a{number}_{parent}"
                method_id = f"a{number}_{parent}_{method}"
                add_node(class_id, f"类 {parent}")
                add_node(method_id, f"方法 {method}")
                edges.update({(file_id, class_id), (class_id, method_id)})
            else:
                symbol_id = f"a{number}_{symbol.replace('<', '_').replace('>', '_')}"
                add_node(symbol_id, f"类 {symbol}" if symbol in class_names else symbol)
                edges.add((file_id, symbol_id))
    lines.extend(f"    {source} --> {target}" for source, target in sorted(edges))
    lines.extend(["```", ""])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Visualize one existing 4.2 retrieval JSON")
    parser.add_argument("retrieval_json", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = json.loads(args.retrieval_json.read_text(encoding="utf-8-sig"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_retrieval(result), encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
