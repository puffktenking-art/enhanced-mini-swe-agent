"""Explain the evidence for exposing V1 results. Scores are tiers, not probabilities."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from ..retrieval import RepoContext, tokens
from .evidence import Anchor, SourceMap, distinctive, production


@dataclass(frozen=True)
class Confidence:
    level: Literal["high", "medium", "low"]
    reasons: tuple[str, ...]
    ranks: tuple[int, ...]


def assess(issue: str, context: RepoContext, sources: SourceMap) -> Confidence:
    if context.revision != sources.revision:
        raise ValueError("Confidence and candidates must refer to the same checkout")
    anchors = sources.extract(issue, from_issue=True)
    named_modules = {m.split(".")[-1] for m in re.findall(r"`([\w.]+)`", issue[:2000])}
    title = {w for w in tokens(issue.partition("\n")[0]) if distinctive(w)}
    terms = {w for w in tokens(issue[:2000]) if distinctive(w)}
    ranks, reasons = [], set()
    for rank, h in enumerate(context.hits, 1):
        if not production(h.path):
            continue
        matches = {a for a in anchors if a.path == h.path}
        stem = PurePosixPath(h.path).stem
        if stem in named_modules and distinctive(stem):
            reasons.add("named module")
        if Anchor(h.path, h.start_line, h.symbol) in matches:
            reasons.add("named symbol")
            ranks.append(rank)
        elif any(not a.symbol and h.start_line <= a.line <= h.end_line for a in matches):
            reasons.add("source line")
            ranks.append(rank)
        elif matches:
            reasons.add("source file")
        words = {w for w in tokens(h.symbol) if distinctive(w)}
        if rank <= 5 and (words & title or len(words & terms) >= 2):
            reasons.add("symbol keywords")
    if ranks:
        level = "high"
    elif reasons:
        level = "medium"
    else:
        level = "low"
    return Confidence(level, tuple(sorted(reasons)), tuple(ranks))
