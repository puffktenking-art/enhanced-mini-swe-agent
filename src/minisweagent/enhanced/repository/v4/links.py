"""Short, source-backed call and inheritance pointers. Leave the primary ranking untouched."""

import ast
from collections import defaultdict
from dataclasses import dataclass

from ..retrieval import RepoContext, RepositoryIndex
from ..shared_context import local_encoding
from .confidence import assess
from .evidence import Anchor, SourceMap
from .navigation import PREFIX
from .policy import Delivery, addresses

LINKED = "V5-Links"
BUDGET = 380


@dataclass(frozen=True)
class Edge:
    reason: str
    target: Anchor
    rank: int


def _access(fn: ast.AST) -> tuple[set[str], set[str], set[str]]:
    reads, writes, parents = set(), set(), set()
    receivers = {"self", "cls"}
    for statement in fn.body:
        if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Name):
            if statement.value.id in receivers:
                receivers.update(t.id for t in statement.targets if isinstance(t, ast.Name))
    for node in ast.walk(fn):
        if not isinstance(node, ast.Attribute):
            continue
        obj = node.value
        if isinstance(obj, ast.Name) and obj.id in receivers:
            (reads if isinstance(node.ctx, ast.Load) else writes).add(node.attr)
        elif isinstance(obj, ast.Call) and isinstance(obj.func, ast.Name) and obj.func.id == "super":
            parents.add(node.attr)
    return reads, writes, parents


def _links(path: str, tree: ast.Module, ranks: dict[Anchor, int]) -> list[Edge]:
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    defs = {}
    children = defaultdict(list)
    for name, cls in classes.items():
        for node in cls.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                anchor = Anchor(path, node.lineno, f"{name}.{node.name}")
                defs[anchor] = _access(node)
                children[name].append(anchor)
    found = []
    for a, rank in ranks.items():
        if a.path != path or a not in defs:
            continue
        cls, method = a.symbol.split(".", 1)
        _, _, parents = defs[a]
        for base in classes[cls].bases:
            if not isinstance(base, ast.Name):
                continue
            for parent in children[base.id]:
                if parent.symbol.split(".")[-1] not in parents:
                    continue
                found.append(Edge("super", parent, rank))
                writes = defs[parent][1]
                for sibling in children[base.id]:
                    if sibling != parent and writes & defs[sibling][0]:
                        found.append(Edge("reads base state", sibling, rank))
        for caller in children[cls]:
            if caller != a and method in defs[caller][0]:
                found.append(Edge("used by", caller, rank))
    return found


def neighbours(index: RepositoryIndex, context: RepoContext, shown: int) -> list[Edge]:
    if context.revision != index.revision or not 0 <= shown <= len(context.hits):
        raise ValueError("Mismatched index or visibility")
    ranked = {Anchor(h.path, h.start_line, h.symbol): i for i, h in enumerate(context.hits[:shown], 1)}
    anchors = {a: i for a, i in ranked.items() if i <= 4 and "." in a.symbol}
    found = []
    root = index.root.resolve()
    for path in sorted({a.path for a in anchors}):
        source = (root / path).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        found.extend(_links(path, tree, anchors))
    priorities = {"super": 0, "used by": 1, "reads base state": 2}
    ordered = sorted(found, key=lambda e: (priorities[e.reason], e.rank, e.target))
    seen = set(ranked)
    chosen = []
    for edge in ordered:
        if edge.target in seen:
            continue
        chosen.append(edge)
        seen.add(edge.target)
        if len(chosen) == 4:
            break
    return chosen


def linked_delivery(
    index: RepositoryIndex, issue: str, ranked: RepoContext, sources: SourceMap
) -> tuple[Delivery, tuple[Anchor, ...]]:
    enc = local_encoding()
    if not enc:
        raise ValueError("Prepare o200k_base")
    confidence = assess(issue, ranked, sources)
    if confidence.level == "low":
        return Delivery(confidence, "", 0, 0), ()
    text, shown = addresses(ranked, 245)
    if not text:
        return Delivery(confidence, "", 0, 0), ()
    displayed = []
    for link in neighbours(index, ranked, shown):
        target = link.target
        entry = f"\n#{link.rank} {link.reason}: {target.path}:{target.line} {target.symbol}"
        if len(enc.encode_ordinary(PREFIX + text + entry)) <= BUDGET:
            text += entry
            displayed.append(target)
    return Delivery(confidence, text, len(enc.encode_ordinary(PREFIX + text)), shown), tuple(displayed)
