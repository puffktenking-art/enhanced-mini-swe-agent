"""Bounded follow-up retrieval from visible output. The original V1 list stays immutable."""

import ast
import re
import textwrap
from dataclasses import dataclass

from ..retrieval import RepoContext, RepositoryIndex, RetrievalHit, Snippet, bm25_scores
from ..shared_context import local_encoding
from .evidence import Anchor, SourceMap

UPDATE = (
    "New unverified locations suggested by visible evidence in the original checkout. "
    "Check current sources before editing."
)
MAX_UPDATES = 2
MAX_NEW = 3
MAX_TOKENS = 240


@dataclass(frozen=True)
class Update:
    locations: tuple[Anchor, ...]
    evidence: tuple[Anchor, ...]
    text: str
    tokens: int


def _key(item: Snippet | RetrievalHit) -> Anchor:
    return Anchor(item.path, item.start_line, item.symbol)


def _direct_calls(item: Snippet) -> set[str]:
    """Only use direct named calls and same-class self/cls calls inside the observed definition."""
    if item.symbol == "<module>":
        return set()
    try:
        tree = ast.parse(textwrap.dedent(item.text))
    except SyntaxError:
        return set()
    if not tree.body or not isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set()
    names = set()
    pending = list(tree.body[0].body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                names.add(f.id)
            if (
                isinstance(f, ast.Attribute)
                and isinstance(f.value, ast.Name)
                and f.value.id in {"self", "cls"}
                and "." in item.symbol
            ):
                names.add(item.symbol.split(".")[0] + "." + f.attr)
        pending.extend(ast.iter_child_nodes(node))
    return names


def _rank(sources: SourceMap, issue: str, evidence: set[Anchor], seen: set[Anchor]) -> list[Anchor]:
    # A traceback line can match both a class and its method. Prefer the smallest matching definition.
    paths = {a.path for a in evidence}
    snippets = [s for path in sorted(paths) for s in sources.by_path[path]]
    direct, called = set(), set()
    for a in sorted(evidence):
        frames = [
            item
            for item in sources.by_path[a.path]
            if item.start_line <= a.line <= item.end_line and (not a.symbol or a.symbol == item.symbol)
        ]
        if frames:
            focus = min(frames, key=lambda s: (s.end_line - s.start_line, -s.start_line))
            direct.add(_key(focus))
            called.update((focus.path, name) for name in _direct_calls(focus))
    query = issue + "\n" + " ".join(sorted(a.symbol for a in evidence if a.symbol))
    lexical = bm25_scores(snippets, query)
    choices = []
    for item, score in zip(snippets, lexical, strict=True):
        key = _key(item)
        if key in seen:
            continue
        if key in direct:
            priority = 3
        elif (item.path, item.symbol) in called:
            priority = 2
        elif score > 0 and not direct and item.symbol != "<module>":
            priority = 1
        else:
            continue
        choices.append((-priority, -score, key))
    return [key for _, _, key in sorted(choices)]


class FollowUp:
    """One instance per issue. Only send previously unseen addresses grounded in new evidence."""

    def __init__(self, index: RepositoryIndex, issue: str, initial: RepoContext, shown: int):
        if index.revision != initial.revision or not 0 <= shown <= len(initial.hits):
            raise ValueError("Invalid retrieval state")
        self.sources = SourceMap(index)
        self.issue = issue
        self.seen = {_key(h) for h in initial.hits[:shown]}
        self.known = self.sources.extract(issue, from_issue=True)
        self.updates: list[Update] = []

    def observe(self, output: str, *, read: tuple[Anchor, ...] = ()) -> Update | None:
        if len(self.updates) >= MAX_UPDATES:
            return None
        self.seen.update(read)
        evidence = self.sources.extract(output) - self.known
        if not evidence or len(evidence) > 18:
            return None
        self.known.update(evidence)
        ranked = _rank(self.sources, self.issue, evidence, self.seen)
        if not ranked:
            return None
        enc = local_encoding()
        if enc is None:
            raise ValueError("Prepare o200k_base before requesting updates")
        text, locations = UPDATE, []
        for anchor in ranked:
            candidate = text + f"\n{anchor.path}:{anchor.line} {anchor.symbol}"
            if len(enc.encode_ordinary(candidate)) <= MAX_TOKENS:
                locations.append(anchor)
                text = candidate
            if len(locations) == MAX_NEW:
                break
        if not locations:
            return None
        result = Update(tuple(locations), tuple(sorted(evidence)), text, len(enc.encode_ordinary(text)))
        self.seen.update(locations)
        self.updates.append(result)
        return result

    def read_locations(self, command: str) -> tuple[Anchor, ...]:
        """Mark addresses covered by a whole-file cat or a bounded sed read, not just search matches."""
        found = set()
        for match in re.finditer(
            r"""(?:^|&&|;)\s*(?:cat\s+|sed\s+-n\s+['"]?(\d{1,7}),(\d{1,7})p['"]?\s+)['"]?([\w./-]+\.py)['"]?\s*(?=$|&&|;)""",
            command,
        ):
            path = self.sources.resolve(match[3], from_issue=False)
            if path:
                for item in self.sources.by_path[path]:
                    if not match[1] or int(match[1]) <= item.start_line <= int(match[2]):
                        found.add(_key(item))
        return tuple(sorted(found))
