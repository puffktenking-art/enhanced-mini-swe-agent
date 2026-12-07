"""Make one evidence-based 4.2 visualization per local development issue."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from .retrieval import RepositoryIndex, retrieve
from .visualize_retrieval import render_retrieval


def visualize_issues(tasks_root: Path, output_dir: Path, top_k: int = 8) -> list[Path]:
    if top_k < 1:
        raise ValueError("top_k must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)
    pages: list[Path] = []
    for task_dir in sorted(tasks_root.iterdir()):
        task_file = task_dir / "task.json"
        repo = task_dir / "repo"
        if not task_file.is_file() or not repo.is_dir():
            continue
        task = json.loads(task_file.read_text(encoding="utf-8-sig"))
        revision = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()
        if revision != task["base_commit"]:
            raise ValueError(f"{task_dir.name}: checkout does not match base_commit")
        index = RepositoryIndex.create(repo, revision)
        context = retrieve(repo, revision, task["problem_statement"], top_k=top_k, index=index)
        if not context.hits:
            continue
        title = task["problem_statement"].splitlines()[0].strip().replace("|", "-")
        page = output_dir / f"{task['instance_id']}.md"
        page.write_text(
            f"# {task['instance_id']}\n\n**Issue 原文标题：** {title}\n\n"
            "**说明：**下面是 B 模块根据题目文本与源码计算出的候选线索；不是大模型给出的根因判断。"
            "没有读取参考补丁或 labels.json，也没有调用模型 API。\n\n"
            + render_retrieval(asdict(context), task["problem_statement"]),
            encoding="utf-8",
        )
        pages.append(page)
    index_page = [
        "# 10 道开发题的 4.2 检索视图",
        "",
        "每页包含题目标题、实际返回的 Top-K 片段、候选文件之间的 import 图、AST 提取的候选符号结构。",
        "这些图是可解释的检索线索，不表示代码已经修好。评价正确性请另看离线逐题报告。",
        "",
    ]
    index_page.extend(f"- [{page.stem}]({page.name})" for page in pages)
    (output_dir / "index.md").write_text("\n".join(index_page) + "\n", encoding="utf-8")
    return pages


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw the B module's actual evidence for every local issue")
    parser.add_argument("tasks_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--top-k", type=int, default=8)
    args = parser.parse_args()
    pages = visualize_issues(args.tasks_root, args.output_dir, args.top_k)
    print(f"Wrote {len(pages)} issue views to {args.output_dir}")


if __name__ == "__main__":
    main()
