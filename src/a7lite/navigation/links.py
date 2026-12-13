"""B V5 source links restricted to the current snapshot."""
import ast
from collections import defaultdict
from dataclasses import dataclass

@dataclass(frozen=True, order=True)
class Anchor:
    path: str
    line: int = 0
    symbol: str = ""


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
