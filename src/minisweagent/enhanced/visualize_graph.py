"""Render one task's AST-derived import neighborhood as a Mermaid Markdown file."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from .retrieval import RepositoryIndex, retrieve


def _safe(text: str) -> str:
    return text.replace('"', "'").replace("<", "&lt;").replace(">", "&gt;")


def render_graph(index: RepositoryIndex, focus: str, hops: int = 1, max_nodes: int = 30, direction: str = "out") -> str:
    if focus not in index.edges:
        raise ValueError(f"focus file is not indexed: {focus}")
    if max_nodes < 1:
        raise ValueError("max_nodes must be positive")
    nodes = [focus, *index.neighbors(focus, direction=direction, hops=hops)[: max_nodes - 1]]
    ids = {path: f"n{number}" for number, path in enumerate(nodes)}
    lines = [
        f"# AST 解析的仓库关系：`{focus}`",
        "",
        "箭头 `A → B` 表示 A 在代码中 import B。图只显示静态可识别的关系。",
        "",
        "```mermaid",
        "flowchart LR",
    ]
    lines.extend(f'    {ids[path]}["{_safe(path)}"]' for path in nodes)
    lines.extend(
        f"    {ids[source]} --> {ids[target]}"
        for source in nodes
        for target in sorted(index.edges[source])
        if target in ids
    )
    lines.extend(
        [
            f"    style {ids[focus]} fill:#fff3b0,stroke:#b7791f,stroke-width:2px",
            "```",
            "",
            "## 此文件中的 AST 符号",
            "",
            "| 符号 | 行号 |",
            "| --- | ---: |",
        ]
    )
    lines.extend(
        f"| `{snippet.symbol}` | {snippet.start_line}–{snippet.end_line} |"
        for snippet in index.snippets
        if snippet.path == focus
    )
    lines.extend(["", "## 静态识别的调用（最多 20 条）", "", "| 调用者 | 目标 |", "| --- | --- |"])
    related_calls = [(caller, target) for caller, target in index.calls if caller.startswith(f"{focus}:")]
    lines.extend(f"| `{caller}` | `{target}` |" for caller, target in related_calls[:20])
    lines.extend(["", "`unknown:` 表示静态分析无法确定调用目标；这不是运行时的真实调用图。", ""])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw a small AST-derived dependency graph for one issue")
    parser.add_argument("task_dir", type=Path, help="Directory containing task.json and repo/")
    parser.add_argument("--focus", help="Repository-relative Python file; default is the top retrieval hit")
    parser.add_argument("--hops", type=int, default=1)
    parser.add_argument("--direction", choices=("out", "in", "both"), default="out")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    task = json.loads((args.task_dir / "task.json").read_text(encoding="utf-8-sig"))
    root = args.task_dir / "repo"
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if revision != task["base_commit"]:
        parser.error("checkout does not match task base_commit")
    index = RepositoryIndex.create(root, revision)
    if args.focus:
        focus = args.focus.replace("\\", "/")
    else:
        context = retrieve(root, revision, task["problem_statement"], index=index)
        if not context.hits:
            parser.error("no code snippets were retrieved")
        focus = context.hits[0].path
    try:
        rendered = render_graph(index, focus, args.hops, direction=args.direction)
    except ValueError as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
