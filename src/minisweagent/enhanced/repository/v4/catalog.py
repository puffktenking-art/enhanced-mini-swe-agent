"""Shortlist original public pytest nodes from B's existing source index."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..retrieval import RepoContext, RepositoryIndex, tokens
from .evidence import Anchor, distinctive, production


def public_node(path: str, symbol: str) -> str:
    file, parts = PurePosixPath(path), symbol.split(".")
    if (
        not re.fullmatch(r"[\w./-]+\.py", path)
        or path.startswith(("/", "-", "."))
        or ".." in file.parts
        or file.as_posix() != path
        or not (
            file.stem.startswith("test_")
            or file.stem.endswith("_test")
            or {"tests", "test", "testing"} & set(file.parts)
        )
        or not parts[-1].startswith("test_")
        or not all(name.isidentifier() for name in parts)
    ):
        return ""
    return "::".join([path, *parts])


@dataclass(frozen=True)
class Catalog:
    revision: str
    candidates: list[dict]
    graph: dict


def catalog(index: RepositoryIndex, issue: str, ranked: RepoContext, links: tuple[Anchor, ...] = ()) -> Catalog:
    """Attach bounded lexical edges to referenced functions in the original checkout, before any edits."""
    if index.revision != ranked.revision:
        raise ValueError("Stale test catalog")
    locations = sorted(
        {(node.path, node.symbol.split(".")[-1]) for node in [*ranked.hits[:8], *links] if production(node.path)}
    )
    locations = [(path, name) for path, name in locations if name.isidentifier() and distinctive(name)]
    modules = {path for path, _ in locations}
    matches = (
        re.compile(r"\b(?:" + "|".join(re.escape(n) for n in sorted({n for _, n in locations})) + r")\b")
        if locations
        else None
    )
    title = {word for word in tokens(issue.partition("\n")[0][:300]) if distinctive(word)}
    keywords = {word for word in tokens(issue[:1500]) if distinctive(word)}
    rows = {}
    for item in index.snippets:
        if not item.symbol.split(".")[-1].startswith("test_"):
            continue
        key = public_node(item.path, item.symbol)
        if not key or key in rows:
            continue
        symbol = item.symbol.split(".")[-1]
        names = set(matches.findall(item.text)) if matches else set()
        shared = modules & index.edges.get(item.path, set())
        references = [f"{path}:{name}" for path, name in locations if name in names and (not shared or path in shared)]
        words = set(tokens(symbol))
        overlap = words & keywords
        if not references and not overlap:
            continue
        priority = (not references, not shared, -len(words & title), -len(overlap), key)
        rows[key] = priority, {"id": key, "path": item.path, "symbol": symbol}, references
    chosen = sorted(rows.values())[:48]
    candidates = [item for _, item, _ in chosen]
    nodes = [{"id": f"{path}:{name}", "path": path, "symbol": name} for path, name in locations]
    edges = [(item["id"], target) for _, item, targets in chosen for target in targets]
    return Catalog(index.revision, candidates, {"nodes": nodes + candidates, "edges": edges})
