"""Small, reproducible repository retriever for issue repair."""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from .feedback import SearchFeedback
from .semantic import Embedder, cosine_scores, reciprocal_rank_fusion

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".tox", "build", "dist"}


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())


@dataclass(frozen=True)
class Snippet:
    path: str
    symbol: str
    start_line: int
    end_line: int
    text: str


@dataclass(frozen=True)
class RetrievalHit:
    path: str
    symbol: str
    start_line: int
    end_line: int
    score: float
    reason: str
    snippet: str


@dataclass(frozen=True)
class RepoContext:
    revision: str
    hits: list[RetrievalHit]
    files_indexed: int
    parse_errors: list[str]
    relations: list[tuple[str, str]]
    calls: list[tuple[str, str]]


RetrievalVariant = Literal["bm25", "bm25_graph", "issue_graph", "issue_graph_embedding", "issue_graph_v2"]


def python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if not any(part in SKIP_DIRS for part in p.relative_to(root).parts))


def imported_module(source: Path, module: str | None, level: int, root: Path) -> str:
    parent = source.relative_to(root).parent.parts
    prefix = parent[: len(parent) - level + 1] if level else ()
    return ".".join((*prefix, *(module.split(".") if module else ())))


def build_index(root: Path) -> tuple[list[Snippet], dict[str, set[str]], list[str], list[tuple[str, str]]]:
    paths = python_files(root)
    known = {p.relative_to(root).as_posix() for p in paths}
    snippets: list[Snippet] = []
    edges: dict[str, set[str]] = {path: set() for path in known}
    errors: list[str] = []
    calls: list[tuple[str, str]] = []
    for file in paths:
        path = file.relative_to(root).as_posix()
        try:
            lines = file.read_text(encoding="utf-8").splitlines()
            tree = ast.parse("\n".join(lines), filename=path)
        except (UnicodeError, SyntaxError) as exc:
            errors.append(f"{path}: {exc}")
            continue
        nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if not nodes:
            snippets.append(Snippet(path, "<module>", 1, min(len(lines), 160), "\n".join(lines[:160])))
        else:
            module_calls = [
                statement
                for statement in tree.body
                if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr))
                and isinstance(getattr(statement, "value", None), ast.Call)
            ]
            groups: list[tuple[int, int]] = []
            for statement in module_calls:
                end = getattr(statement, "end_lineno", statement.lineno)
                if groups and statement.lineno <= groups[-1][1] + 1:
                    groups[-1] = (groups[-1][0], end)
                else:
                    groups.append((statement.lineno, end))
            snippets.extend(
                Snippet(path, "<module>", start, end, "\n".join(lines[start - 1 : end]))
                for start, end in groups
            )
        for node in nodes:
            end = getattr(node, "end_lineno", node.lineno)
            shown_end = min(end, node.lineno + 159)
            snippets.append(
                Snippet(
                    path, node.name, node.lineno, shown_end, "\n".join(lines[node.lineno - 1 : shown_end])
                )
            )
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        finish = getattr(method, "end_lineno", method.lineno)
                        shown_finish = min(finish, method.lineno + 159)
                        snippets.append(
                            Snippet(
                                path,
                                f"{node.name}.{method.name}",
                                method.lineno,
                                shown_finish,
                                "\n".join(lines[method.lineno - 1 : shown_finish]),
                            )
                        )
        aliases: dict[str, str] = {}
        local_defs = {
            node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
                for alias in node.names:
                    aliases[alias.asname or alias.name.split(".")[0]] = alias.name
            elif isinstance(node, ast.ImportFrom):
                base = imported_module(file, node.module, node.level, root)
                names = [base, *(f"{base}.{alias.name}" for alias in node.names)]
                for alias in node.names:
                    aliases[alias.asname or alias.name] = f"{base}.{alias.name}"
            for name in names:
                candidate = name.replace(".", "/")
                for target in (f"{candidate}.py", f"{candidate}/__init__.py"):
                    if target in known and target != path:
                        edges[path].add(target)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                called = child.func
                if isinstance(called, ast.Name):
                    target = aliases.get(
                        called.id, f"{path}:{called.id}" if called.id in local_defs else f"unknown:{called.id}"
                    )
                elif isinstance(called, ast.Attribute) and isinstance(called.value, ast.Name):
                    target = (
                        f"{aliases[called.value.id]}.{called.attr}"
                        if called.value.id in aliases
                        else f"unknown:{called.value.id}.{called.attr}"
                    )
                else:
                    continue
                calls.append((f"{path}:{node.name}", target))
    return snippets, edges, errors, sorted(set(calls))


@dataclass
class RepositoryIndex:
    """Reusable index for one isolated task checkout; refresh after repository edits."""

    root: Path
    revision: str
    snippets: list[Snippet]
    edges: dict[str, set[str]]
    errors: list[str]
    calls: list[tuple[str, str]]

    @classmethod
    def create(cls, root: Path, revision: str) -> RepositoryIndex:
        return cls(root.resolve(), revision, *build_index(root))

    def refresh(self, revision: str, changed_paths: set[str] | None = None) -> None:
        if revision != self.revision or changed_paths:
            self.snippets, self.edges, self.errors, self.calls = build_index(self.root)
            self.revision = revision

    def neighbors(self, path: str, *, direction: str = "both", hops: int = 1) -> list[str]:
        if direction not in {"out", "in", "both"} or hops < 1:
            raise ValueError("direction must be out/in/both and hops must be positive")
        reverse: dict[str, set[str]] = {p: set() for p in self.edges}
        for source, targets in self.edges.items():
            for target in targets:
                reverse[target].add(source)
        seen = {path}
        frontier = {path}
        for _ in range(hops):
            following: set[str] = set()
            for current in frontier:
                if direction in {"out", "both"}:
                    following.update(self.edges.get(current, ()))
                if direction in {"in", "both"}:
                    following.update(reverse.get(current, ()))
            frontier = following - seen
            seen.update(frontier)
        return sorted(seen - {path})


def bm25_scores(snippets: list[Snippet], query: str) -> list[float]:
    documents = [tokens(f"{s.path} {s.symbol} {s.text}") for s in snippets]
    counts = [Counter(document) for document in documents]
    n = len(documents)
    average = sum(map(len, documents)) / n if n else 1
    frequency = Counter(term for count in counts for term in count)
    scores: list[float] = []
    for document, count in zip(documents, counts):
        score = 0.0
        for term in set(tokens(query)):
            if not count[term]:
                continue
            idf = math.log(1 + (n - frequency[term] + 0.5) / (frequency[term] + 0.5))
            score += idf * count[term] * 2.2 / (count[term] + 1.2 * (0.25 + 0.75 * len(document) / average))
        scores.append(score)
    return scores


def issue_hint_scores(snippets: list[Snippet], issue: str) -> list[float]:
    """Use issue text only, with extra weight on named symbols and the title."""
    title = issue.splitlines()[0][:300]
    narrative = re.split(r"Traceback|Steps To Reproduce", issue, maxsplit=1, flags=re.IGNORECASE)[0][:2000]
    named = {name.lower() for name in re.findall(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w+)+\b", narrative)}
    named.update(name.lower() for name in re.findall(r"`([A-Za-z_]\w*)`", narrative))
    paths = {path.lower() for path in re.findall(r"[\w./-]+\.py\b", narrative)}
    title_scores = bm25_scores(snippets, title)
    bonuses: list[float] = []
    for snippet, title_score in zip(snippets, title_scores):
        symbol = snippet.symbol.lower()
        explicit = symbol in named or any(name.endswith(f".{symbol}") for name in named)
        path = snippet.path.lower()
        mentioned_path = any(
            named_path == path
            or named_path.endswith(f"/{path}")
            or (named_path == Path(path).name and named_path != "__init__.py")
            for named_path in paths
        )
        bonuses.append(0.7 * title_score + (100 if explicit else 0) + (20 if mentioned_path else 0))
    return bonuses


def issue_location_scores(snippets: list[Snippet], issue: str) -> list[float]:
    """Prioritize the function containing a source location named in a visible traceback."""
    locations = [
        (Path(path.replace("\\", "/")).name, int(line))
        for path, line in re.findall(r"([\w./\\-]+\.py):\s*(\d+)", issue)
    ]
    locations.extend(
        (Path(path.replace("\\", "/")).name, int(line))
        for path, line in re.findall(r'File ["\']([^"\']+\.py)["\'], line (\d+)', issue)
    )
    locations.extend(
        (Path(path.replace("\\", "/")).name, int(line))
        for path, line in re.findall(r"([\w./\\-]+\.py)`? at line (\d+)", issue, flags=re.IGNORECASE)
    )
    return [
        80.0 if any(Path(snippet.path).name == name and snippet.start_line <= line <= snippet.end_line for name, line in locations) else 0.0
        for snippet in snippets
    ]


def traceback_symbol_scores(snippets: list[Snippet], issue: str) -> list[float]:
    """Match visible stack-frame symbols even when reported source lines have drifted."""
    frames = re.findall(r'File ["\']([^"\']+\.py)["\'], line \d+, in ([\w.]+)', issue)
    title_names = set(re.findall(r"\b[A-Za-z_]\w*\b", issue.splitlines()[0] if issue else ""))
    scores = []
    for snippet in snippets:
        source_paths = {snippet.path, snippet.path.removeprefix("src/")}
        matched = any(
            any(path.replace("\\", "/").endswith("/" + source)
                or path.replace("\\", "/") == source for source in source_paths)
            and (snippet.symbol == symbol or snippet.symbol.endswith("." + symbol))
            for path, symbol in frames
        )
        owner = snippet.symbol.split(".")[0]
        scores.append((80.0 + (40.0 if owner in title_names else 0.0)) if matched else 0.0)
    return scores


def retrieve(
    root: Path,
    revision: str,
    query: str,
    top_k: int = 8,
    graph: bool = True,
    feedback: SearchFeedback | None = None,
    embed: Embedder | None = None,
    index: RepositoryIndex | None = None,
    issue_aware: bool = True,
    evidence_ranked: bool = False,
) -> RepoContext:
    if top_k < 1:
        raise ValueError("top_k must be positive")
    if index is not None and (index.root != root.resolve() or index.revision != revision):
        raise ValueError("repository index does not match checkout or revision; refresh it first")
    snippets, edges, errors, calls = (
        (index.snippets, index.edges, index.errors, index.calls) if index else build_index(root)
    )
    scores = bm25_scores(snippets, query)
    if issue_aware:
        scores = [base + bonus for base, bonus in zip(scores, issue_hint_scores(snippets, query))]
        scores = [base + bonus for base, bonus in zip(scores, issue_location_scores(snippets, query))]
    symbol_scores = traceback_symbol_scores(snippets, query) if evidence_ranked else [0.0] * len(snippets)
    if evidence_ranked:
        scores = [score + bonus for score, bonus in zip(scores, symbol_scores)]
    if feedback:
        feedback_scores = bm25_scores(snippets, feedback.query)
        scores = [base + 0.5 * extra for base, extra in zip(scores, feedback_scores)]
    if embed and snippets:
        lexical_rank = sorted(range(len(snippets)), key=lambda i: -scores[i])
        candidates = lexical_rank[: min(50, len(lexical_rank))]
        semantic = cosine_scores(
            f"{query[:1200]} {feedback.query[-1200:]}" if feedback else query,
            [f"{snippets[i].path} {snippets[i].symbol} {snippets[i].text[:4000]}" for i in candidates],
            embed,
        )
        semantic_rank = [candidates[i] for i in sorted(range(len(candidates)), key=lambda i: -semantic[i])]
        fused = reciprocal_rank_fusion([lexical_rank, semantic_rank])
        scores = [fused[i] for i in range(len(snippets))]
    if feedback:
        path_names = {Path(path).name for path in feedback.paths}
        scores = [
            score + 3 if snippet.path in feedback.paths or Path(snippet.path).name in path_names else score
            for score, snippet in zip(scores, snippets)
        ]
    ranked = sorted(range(len(snippets)), key=lambda i: (-scores[i], snippets[i].path, snippets[i].start_line))
    supported: set[int] = set()
    if evidence_ranked and graph:
        # Graph connectivity is weak supporting evidence, never a reserved candidate slot.
        seeds = [i for i in ranked if scores[i] > 0][:3]
        support: dict[str, float] = {}
        for i in seeds:
            for neighbor in edges[snippets[i].path]:
                support[neighbor] = max(support.get(neighbor, 0), 0.05 * scores[i])
        supported = {i for i in ranked if i not in seeds and scores[i] > 0 and snippets[i].path in support}
        scores = [score + support[snippets[i].path] if i in supported else score for i, score in enumerate(scores)]
        ranked = sorted(ranked, key=lambda i: (-scores[i], snippets[i].path, snippets[i].start_line))
    seed_limit = max(1, top_k - 2) if graph and not evidence_ranked else top_k
    selected = [i for i in ranked if scores[i] > 0][:seed_limit]
    reasons = {
        i: (
            "test failure"
            if feedback and (snippets[i].path in feedback.paths or Path(snippets[i].path).name in path_names)
            else "hybrid"
            if embed
            else "issue hints + BM25"
            if issue_aware
            else "BM25"
        )
        for i in selected
    }
    if evidence_ranked:
        for i in selected:
            if symbol_scores[i]:
                reasons[i] += " + traceback symbol"
            if i in supported:
                reasons[i] += " + import support"
    if graph and not evidence_ranked:
        neighbors = {neighbor for i in selected for neighbor in edges[snippets[i].path]}
        neighbors -= {snippets[i].path for i in selected}
        for path in sorted(
            neighbors, key=lambda p: -max((scores[i] for i in ranked if snippets[i].path == p), default=0)
        ):
            candidates = [i for i in ranked if snippets[i].path == path and i not in reasons]
            if candidates and len(selected) < top_k:
                selected.append(candidates[0])
                reasons[candidates[0]] = "import graph"
    for i in ranked:
        if len(selected) >= top_k:
            break
        if scores[i] > 0 and i not in reasons:
            selected.append(i)
            reasons[i] = "hybrid" if embed else "issue hints + BM25" if issue_aware else "BM25"
    hits = [
        RetrievalHit(
            snippets[i].path,
            snippets[i].symbol,
            snippets[i].start_line,
            snippets[i].end_line,
            round(scores[i], 4),
            reasons[i],
            snippets[i].text,
        )
        for i in selected
    ]
    hit_paths = {hit.path for hit in hits}
    relations = sorted(
        (source, target)
        for source, targets in edges.items()
        for target in targets
        if source in hit_paths or target in hit_paths
    )
    related_calls = [call for call in calls if call[0].split(":", 1)[0] in hit_paths]
    return RepoContext(revision, hits, len(edges), errors, relations[:100], related_calls[:100])


def retrieve_variant(
    root: Path,
    revision: str,
    query: str,
    *,
    variant: RetrievalVariant = "issue_graph",
    top_k: int = 8,
    feedback: SearchFeedback | None = None,
    embed: Embedder | None = None,
    index: RepositoryIndex | None = None,
) -> RepoContext:
    if variant not in {"bm25", "bm25_graph", "issue_graph", "issue_graph_embedding", "issue_graph_v2"}:
        raise ValueError(f"unknown retrieval variant: {variant}")
    if variant == "issue_graph_embedding" and embed is None:
        raise ValueError("issue_graph_embedding requires an embedder")
    return retrieve(
        root,
        revision,
        query,
        top_k=top_k,
        graph=variant != "bm25",
        feedback=feedback,
        embed=embed if variant == "issue_graph_embedding" else None,
        index=index,
        issue_aware=variant in {"issue_graph", "issue_graph_embedding", "issue_graph_v2"},
        evidence_ranked=variant == "issue_graph_v2",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Retrieve repository code for a SWE-bench task without using reference patches"
    )
    parser.add_argument("task", type=Path, help="JSON with instance_id, repo, base_commit and problem_statement")
    parser.add_argument("repository", type=Path, help="Checkout at the task's base_commit")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--no-graph", action="store_true")
    parser.add_argument("--output", type=Path, help="Write the retrieved context as UTF-8 JSON")
    args = parser.parse_args()
    task = json.loads(args.task.read_text(encoding="utf-8-sig"))
    checked_out = subprocess.run(
        ["git", "-C", str(args.repository), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if checked_out != task["base_commit"]:
        parser.error(f"repository HEAD {checked_out} does not match task base_commit {task['base_commit']}")
    context = retrieve(args.repository, task["base_commit"], task["problem_statement"], args.top_k, not args.no_graph)
    rendered = json.dumps(asdict(context), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(args.output)
    else:
        print(rendered)


if __name__ == "__main__":
    main()
