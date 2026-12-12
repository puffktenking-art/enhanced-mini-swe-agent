"""Three independent, bounded refinements of frozen issue_graph retrieval."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import replace

from ..retrieval import (
    RepoContext,
    RepositoryIndex,
    RetrievalHit,
    Snippet,
    bm25_scores,
    retrieve_variant,
    tokens,
)

VARIANTS = ("V1", "V3-A", "V3-B", "V3-C")
TOP_K = 8
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
STOP = set(
    "a an and are as at be by can do for from has have i if in is it of on or self that the this to was when with not".split()
)


def key(item: RetrievalHit | Snippet) -> tuple[str, str, int]:
    return item.path, item.symbol, item.start_line


def _insert(hits: list[RetrievalHit], position: int, new: RetrievalHit) -> list[RetrievalHit]:
    others = [hit for hit in hits if key(hit) != key(new)]
    return (others[:position] + [new] + others[position:])[:TOP_K]


def _called_symbols(hit: RetrievalHit, node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[str, int]]:
    # A local function's body does not run when its definition is encountered.
    pending = list(node.body)
    direct = []
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(current, ast.Call) and current.lineno <= hit.end_line:
            direct.append(current)
        pending.extend(ast.iter_child_nodes(current))
    calls = sorted(
        direct,
        key=lambda c: (c.lineno, c.col_offset),
    )
    for call in calls:
        f = call.func
        if isinstance(f, ast.Name):
            yield f.id, call.lineno
        elif (
            isinstance(f, ast.Attribute)
            and isinstance(f.value, ast.Name)
            and f.value.id in {"self", "cls"}
            and "." in hit.symbol
        ):
            yield hit.symbol.split(".")[0] + "." + f.attr, call.lineno


def _calls(index: RepositoryIndex, issue: str, hits: list[RetrievalHit], trees: dict) -> list[RetrievalHit]:
    """Require corroboration by BM25 and a direct same-file AST call."""
    lexical = retrieve_variant(index.root, index.revision, issue, variant="bm25", top_k=TOP_K, index=index)
    seen = {key(h) for h in hits}
    choices = []
    for i, hit in enumerate(hits[:-1]):
        functions = {}
        for node in trees[hit.path].body:
            if isinstance(node, FUNCTIONS):
                functions[node.name] = node
            elif isinstance(node, ast.ClassDef):
                functions.update({f"{node.name}.{m.name}": m for m in node.body if isinstance(m, FUNCTIONS)})
        caller = functions.get(hit.symbol)
        if caller is None or caller.lineno != hit.start_line:
            continue
        for name, line in _called_symbols(hit, caller):
            target = functions.get(name)
            if target is None:
                continue
            for j, candidate in enumerate(lexical.hits):
                if key(candidate) == (hit.path, name, target.lineno) and key(candidate) not in seen:
                    choices.append((j, i, line))
    if not choices:
        return hits
    j, i, line = min(choices)
    reason = f"V3-A: {hits[i].symbol} calls at L{line}, BM25 #{j + 1}"
    return _insert(hits, i + 1, replace(lexical.hits[j], reason=reason))


def _local_best(candidates: list[Snippet], issue: str) -> tuple[Snippet, float] | None:
    """Exclude common file/class prefixes; require evidence specific to the body or method name."""
    if not candidates:
        return None
    terms = set(tokens(issue)) - STOP
    title = set(tokens(issue.partition("\n")[0])) - STOP
    identifiers = {s.lower() for s in re.findall(r"\b[A-Za-z_]\w*\b", issue)}
    local = [replace(s, path="", symbol=s.symbol.split(".")[-1]) for s in candidates]
    scores = bm25_scores(local, " ".join(sorted(terms)))
    ranked = []
    for snippet, score, source in zip(candidates, scores, local):
        named = set(tokens(source.symbol)) - STOP
        matched = set(tokens(source.text)) & terms
        explicit = source.symbol.lower() in identifiers
        if not explicit and (len(matched) < 2 or not (matched & title or named & terms)):
            continue
        score += 3 * explicit + len(named & terms) + 0.5 * len(matched & title)
        ranked.append((snippet, score))
    return max(ranked, key=lambda item: item[1], default=None)


def _local(
    index: RepositoryIndex, issue: str, hits: list[RetrievalHit], trees: dict, *, by_class: bool
) -> list[RetrievalHit]:
    definitions = {}
    for path, tree in trees.items():
        for node in tree.body:
            if isinstance(node, FUNCTIONS):
                definitions[path, node.name, node.lineno] = None
            elif isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, FUNCTIONS):
                        definitions[path, f"{node.name}.{method.name}", method.lineno] = (path, node.name, node.lineno)
    functions = [s for s in index.snippets if key(s) in definitions]
    if by_class:
        parents = set(definitions.values())
        anchors = [h for h in hits if key(h) in parents][:3]
    else:
        paths = list(dict.fromkeys(h.path for h in hits))[:3]
        anchors = [next(h for h in hits if h.path == path) for path in paths]
    result = hits
    for anchor in anchors:
        if anchor not in result:
            continue
        if by_class:
            pool = [s for s in functions if definitions[key(s)] == key(anchor)]
            reason = f"V3-C: method of {anchor.symbol}"
        else:
            pool = [s for s in functions if s.path == anchor.path]
            reason = f"V3-B: local BM25 in {anchor.path}"
        winner = _local_best(pool, issue)
        if not winner:
            continue
        candidate, score = winner
        pos = result.index(anchor)
        if any(key(h) == key(candidate) for h in result[: pos + 1]):
            continue
        # Retain the first function from a file if it already leads that file.
        if not by_class and key(anchor) in definitions:
            pos += 1
        hit = RetrievalHit(
            candidate.path,
            candidate.symbol,
            candidate.start_line,
            candidate.end_line,
            round(score, 4),
            reason,
            candidate.text,
        )
        result = _insert(result, pos, hit)
    return result


def refine(index: RepositoryIndex, issue: str, v1: RepoContext, variant: str) -> RepoContext:
    """Always pass the untouched V1 Top-8 as the starting point."""
    if v1.revision != index.revision or variant not in VARIANTS:
        raise ValueError("Unknown variant or revision mismatch")
    if variant == "V1":
        return v1
    trees = {
        p: ast.parse("\n".join((index.root / p).read_text(encoding="utf-8").splitlines()), filename=p)
        for p in sorted({h.path for h in v1.hits})
    }
    if variant == "V3-A":
        hits = _calls(index, issue, v1.hits, trees)
    else:
        hits = _local(index, issue, v1.hits, trees, by_class=variant == "V3-C")
    if hits == v1.hits:
        return v1
    paths = {h.path for h in hits}
    relations = sorted(
        (src, dst) for src, targets in index.edges.items() for dst in targets if src in paths or dst in paths
    )
    calls = [c for c in index.calls if c[0].split(":", 1)[0] in paths]
    return replace(v1, hits=hits, relations=relations[:100], calls=calls[:100])


def retrieve_v3(index: RepositoryIndex, issue: str, variant: str) -> RepoContext:
    base = retrieve_variant(index.root, index.revision, issue, variant="issue_graph", top_k=TOP_K, index=index)
    return refine(index, issue, base, variant)
