"""Present one fixed retrieval ranking to a model in small pages."""

from __future__ import annotations

from dataclasses import dataclass

from .retrieval import RepoContext


@dataclass(frozen=True)
class ContextPage:
    text: str
    start_rank: int
    end_rank: int
    has_more: bool


def context_page(context: RepoContext, *, start: int = 0, count: int = 3) -> ContextPage:
    if start < 0 or count < 1:
        raise ValueError("start must be non-negative and count must be positive")
    hits = context.hits[start : start + count]
    blocks = [
        f"Rank {start + offset + 1}: {hit.path}:{hit.start_line}-{hit.end_line}\n"
        f"Symbol: {hit.symbol}\nReason: {hit.reason}\n```python\n{hit.snippet}\n```"
        for offset, hit in enumerate(hits)
    ]
    return ContextPage("\n\n".join(blocks), start + 1 if hits else 0, start + len(hits), start + len(hits) < len(context.hits))
