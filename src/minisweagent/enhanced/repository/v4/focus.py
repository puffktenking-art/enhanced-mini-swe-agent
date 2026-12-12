"""Optional function-level refinement. Keep V1's file coverage and all non-class definitions."""

import re
from collections import Counter
from dataclasses import replace

from ..retrieval import RepoContext, RepositoryIndex, RetrievalHit
from ..v3 import key, refine
from .evidence import SourceMap, production

FOCUS = "V4-Focus"


def focus(index: RepositoryIndex, issue: str, original: RepoContext, sources: SourceMap) -> RepoContext:
    if index.revision != original.revision or index.revision != sources.revision:
        raise ValueError("Ranking and index must refer to the same checkout")
    # V3-C proposes a method within a highly ranked class. Promote it into that class's
    # slot rather than evicting the last V1 candidate from an unrelated file.
    hits = original.hits.copy()
    proposed = refine(index, issue, original, "V3-C")
    for candidate in proposed.hits:
        if not candidate.reason.startswith("V3-C: method of ") or not production(candidate.path):
            continue
        parent = candidate.symbol.split(".")[0]
        slot = next((i for i, h in enumerate(hits) if (h.path, h.symbol) == (candidate.path, parent)), None)
        if slot is None:
            continue
        old = next((i for i, h in enumerate(hits) if key(h) == key(candidate)), None)
        if old is not None:
            if old > slot:
                hits[slot], hits[old] = hits[old], hits[slot]
        else:
            hits[slot] = replace(candidate, reason="V4: method within a V1 class")

    # Recover a unique named class/function in the title when lexical scoring missed its file.
    # Do not evict a file's only address, a function, or any of the first three suggestions.
    seen = {key(h) for h in hits}
    counts = Counter(h.path for h in hits)
    for anchor in sorted(sources.extract(issue.partition("\n")[0], from_issue=True)):
        if not anchor.symbol or anchor.path in counts or (anchor.path, anchor.symbol, anchor.line) in seen:
            continue
        if not re.search(r"[a-z][A-Z]|[a-z]_[a-z]", anchor.symbol):
            continue
        slot = next(
            (i for i in range(len(hits) - 1, 2, -1) if counts[hits[i].path] > 1 and hits[i].symbol == "<module>"), None
        )
        if slot is None:
            continue
        item = next(
            s for s in sources.by_path[anchor.path] if s.start_line == anchor.line and s.symbol == anchor.symbol
        )
        hits[slot] = RetrievalHit(
            item.path,
            item.symbol,
            item.start_line,
            item.end_line,
            0.0,
            "V4: uniquely named in the issue title",
            item.text,
        )
        break
    if hits == original.hits:
        return original
    paths = {h.path for h in hits}
    relations = sorted(
        (src, dst) for src, neighbors in index.edges.items() for dst in neighbors if src in paths or dst in paths
    )
    calls = [c for c in index.calls if c[0].split(":", 1)[0] in paths]
    return replace(original, hits=hits, relations=relations[:100], calls=calls[:100])
