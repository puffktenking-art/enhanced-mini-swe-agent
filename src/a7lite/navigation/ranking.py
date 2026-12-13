"""B's lexical and issue scoring. No graph quota or semantic API."""
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())


@dataclass(frozen=True)
class Snippet:
    path: str
    symbol: str
    start_line: int
    end_line: int
    text: str


def bm25_scores(snippets: list[Snippet], query: str) -> list[float]:
    documents = [tokens(f"{s.path} {s.symbol} {s.text}") for s in snippets]
    counts = [Counter(document) for document in documents]
    n = len(documents)
    average = max(1, sum(map(len, documents)) / n) if n else 1
    frequency = Counter(term for count in counts for term in count)
    scores: list[float] = []
    terms = sorted(set(tokens(query)))
    for document, count in zip(documents, counts):
        score = 0.0
        for term in terms:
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


STOP = set(
    "a an and are as at be by can do for from has have i if in is it of on or self that the this to was when with not".split()
)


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
