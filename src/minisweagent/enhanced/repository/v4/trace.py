"""Supplement the compact navigation list with invoked definitions and existing, related tests."""

import re
from dataclasses import replace
from pathlib import PurePosixPath

from ..retrieval import RepoContext, RepositoryIndex, tokens
from ..shared_context import local_encoding
from .evidence import IDENTIFIER, Anchor, SourceMap, distinctive
from .links import linked_delivery
from .navigation import PREFIX
from .policy import Delivery

TRACE = "V6-Trace"
BUDGET = 435


def invocations(issue: str, sources: SourceMap) -> list[Anchor]:
    """Only explicit calls that resolve to a single production definition."""
    names = []
    for match in IDENTIFIER.finditer(issue[:12000]):
        if not re.match(r"\s*\(", issue[match.end() : match.end() + 8]):
            continue
        parts = match[0].split(".")
        qualified = ".".join(parts[-2:])
        suffix = parts[-1]
        if not distinctive(suffix):
            continue
        candidates = sources.symbols.get(qualified) or sources.symbols.get(suffix, set())
        if len(candidates) != 1:
            continue
        (anchor,) = candidates
        ctor = sources.symbols.get(anchor.symbol + ".__init__", set())
        if len(ctor) == 1 and next(iter(ctor)).path == anchor.path:
            anchor = next(iter(ctor))
        if anchor not in names:
            names.append(anchor)
    return names[:3]


def related_tests(index: RepositoryIndex, issue: str, symbols: list[Anchor]) -> list[Anchor]:
    """Find address-only regression test suggestions. Never run commands derived from text."""
    names = {part for s in symbols for part in s.symbol.split(".") if distinctive(part)}
    if not names:
        return []
    target = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")\b")
    words = {t for t in tokens(issue[:1300]) if distinctive(t)}
    title = set(tokens(issue[:1300].partition("\n")[0])) & words
    choices = []
    for item in index.snippets:
        name = item.symbol.split(".")[-1]
        if not name.startswith("test_") or not target.search(item.text):
            continue
        path = PurePosixPath(item.path)
        if not ({"test", "tests", "testing"} & set(path.parts) or path.stem.startswith("test_")):
            continue
        overlap = words.intersection(tokens(name))
        choices.append((-len(title & overlap), -len(overlap), Anchor(item.path, item.start_line, item.symbol)))
    return [a for _, _, a in sorted(choices)[:2]]


def traced_delivery(
    index: RepositoryIndex, issue: str, ranked: RepoContext, sources: SourceMap
) -> tuple[Delivery, tuple[Anchor, ...]]:
    enc = local_encoding()
    if not enc:
        raise ValueError("Prepare o200k_base")
    delivery, links = linked_delivery(index, issue, ranked, sources)
    primary = [Anchor(h.path, h.start_line, h.symbol) for h in ranked.hits[: delivery.shown]]
    extra = list(links)
    calls = invocations(issue, sources)
    tests = related_tests(index, issue, calls + primary[:2])
    text = delivery.text
    for reason, group in (("Issue call", calls), ("Related public test", tests)):
        for anchor in group:
            if anchor in primary or anchor in extra:
                continue
            entry = f"{reason} (verify): {anchor.path}:{anchor.line} {anchor.symbol}"
            candidate = (text + "\n" + entry).strip()
            if len(enc.encode_ordinary(PREFIX + candidate)) <= BUDGET:
                text = candidate
                extra.append(anchor)
    size = len(enc.encode_ordinary(PREFIX + text)) if text else 0
    return replace(delivery, text=text, tokens=size), tuple(extra)
