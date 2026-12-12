"""Post-retrieval scoring against base-side Python edits. Labels never go into retrieval."""

import ast
import csv
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean

from b42_sources import write

METHODS = {"Baseline": "bm25", "Graph": "bm25_graph", "V1": "issue_graph"}
KS = (1, 3, 5, 8)


def changes(patch):
    """Track exact old-side deletions and the point between old lines for insertions."""
    edited = defaultdict(set)
    path = line = None
    for text in patch.splitlines():
        if text.startswith("diff --git "):
            path = line = None
        elif line is None and text.startswith("--- a/"):
            path = text[6:].split("\t")[0]
            p = Path(path)
            if (
                not path.endswith(".py")
                or p.is_absolute()
                or ".." in p.parts
                or any(s in {"test", "tests"} for s in p.parts)
                or p.name.startswith("test_")
                or p.name.endswith("_test.py")
            ):
                path = None
            if path:
                edited[path] = set()
        elif path and text.startswith("@@ "):
            match = re.match(r"@@ -(\d+)(?:,(\d+))? ", text)
            line = int(match[1]) + (match[2] == "0")
        elif path and line is not None:
            if text.startswith("-"):
                edited[path].add(line)
            if text.startswith("+"):
                edited[path].add(line - 0.5)
            if text.startswith((" ", "-")):
                line += 1
    return edited


def targets(repo, patch):
    edited = changes(patch)
    functions = set()
    notes = []
    for path, positions in edited.items():
        file = (repo / path).resolve()
        if not file.is_relative_to(repo.resolve()) or not file.is_file():
            raise ValueError(f"Missing base file {path}")
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except (UnicodeError, SyntaxError):
            notes.append(f"{path}: AST unavailable")
            continue
        for node in tree.body:
            candidates = node.body if isinstance(node, ast.ClassDef) else [node]
            for func in candidates:
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                start = min([func.lineno, *(d.lineno for d in func.decorator_list)])
                if any(start <= point <= func.end_lineno for point in positions):
                    prefix = f"{node.name}." if isinstance(node, ast.ClassDef) else ""
                    functions.add((path, prefix + func.name, func.lineno))
    if not functions:
        notes.append("No mapped existing function or method")
    return sorted(edited), sorted(functions), notes


def metrics(items, expected, level):
    keys = [
        h["path"] if level == "file" else (h["path"], h["symbol"], h["start_line"])
        for h in items
    ]
    rank = next((i for i, key in enumerate(keys, 1) if key in expected), None)
    result = {
        f"{level}_rank": rank,
        f"{level}_mrr@8": (1 / rank if rank else 0) if expected else None,
    }
    for k in KS:
        count = len(set(keys[:k]).intersection(expected))
        result[f"{level}_hit@{k}"] = int(count > 0) if expected else None
        result[f"{level}_recall@{k}"] = count / len(expected) if expected else None
    return result


def score(repo, patch, output):
    files, functions, notes = targets(repo, patch)
    output.update(files=files, functions=functions, notes=notes)
    for context in output["methods"].values():
        context["metrics"] = metrics(context["hits"], files, "file") | metrics(
            context["hits"], functions, "function"
        )


def csv_table(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def summarize(folder, results, expected, chosen=None):
    rows = []
    for result in results:
        for method, data in result["methods"].items():
            rows.append(
                dict(
                    issue=result["instance_id"],
                    method=method,
                    **data["metrics"],
                    context_tokens=data["tokens"],
                    search_seconds=data["seconds"],
                    index_seconds=result["index_seconds"],
                    parse_errors=len(result["parse_errors"]),
                    files=" | ".join(result["files"]),
                    functions=" | ".join(
                        f"{p}:{n}@{i}" for p, n, i in result["functions"]
                    ),
                )
            )
    csv_table(folder / "per-issue.csv", rows)
    summary = []
    for method in METHODS:
        group = [row for row in rows if row["method"] == method]
        record = {"method": method, "tasks": len(group)}
        for level in ("file", "function"):
            record[level + "_tasks"] = sum(
                row[level + "_hit@8"] is not None for row in group
            )
        for key in group[0]:
            if "@" in key or key in (
                "context_tokens",
                "search_seconds",
                "index_seconds",
            ):
                values = [row[key] for row in group if row[key] is not None]
                record[key] = mean(values) if values else None
        summary.append(record)
    csv_table(folder / "summary.csv", summary)
    write(folder / "summary.json", summary)

    def fmt(value):
        return f"{value:.3f}" if value is not None else "—"

    lines = [
        f"# 4.2 定位评测 · {folder.name} · {len(results)}/{expected} 题",
        "",
        "以返回的前 8 个代码片段为准，位置从 1 开始。Hit 表示至少命中一个参考目标，Recall 为每题参考目标覆盖比例的平均值，MRR 为首个正确排名倒数的平均值，未命中计 0。",
        "函数目标由修复差异的旧版行号自动映射到函数和类方法。新增函数、模块级修改或边界插入可能无法映射，无目标题只从对应指标分母剔除。参考改动仅用于评分。结果衡量定位，不衡量修复。",
        "Token 为 o200k_base 对完整检索上下文的计数。索引共用，检索时间不含下载和建索引。",
        "",
        "| 方法 | 文件题数 | 文件 Hit@8 | 函数题数 | 函数 Hit@1 | Hit@3 | Hit@5 | Hit@8 | Recall@8 | MRR@8 | 平均 Token |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summary:
        cells = [
            s["method"],
            str(s["file_tasks"]),
            fmt(s["file_hit@8"]),
            str(s["function_tasks"]),
        ]
        cells += [fmt(s["function_hit@" + str(k)]) for k in KS]
        cells += [
            fmt(s["function_recall@8"]),
            fmt(s["function_mrr@8"]),
            str(round(s["context_tokens"])),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    if chosen:
        lines += [
            "",
            f"Dev 冻结的推荐展示条数为 {chosen}，三组都保留前 8 个片段供比较。",
        ]
    lines += [
        "",
        "## 首个目标函数的排名",
        "",
        "| 题号 | Baseline | Graph | V1 |",
        "|---|---:|---:|---:|",
    ]
    for r in results:
        ranks = [
            str(
                r["methods"][method]["metrics"]["function_rank"]
                or ("未命中" if r["functions"] else "无标签")
            )
            for method in METHODS
        ]
        lines.append("| " + " | ".join([r["instance_id"], *ranks]) + " |")
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return summary
