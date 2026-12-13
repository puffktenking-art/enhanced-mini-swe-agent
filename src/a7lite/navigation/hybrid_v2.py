"""Hybrid V2. Rerank offline, expose three addresses and up to two fallback leads."""
import re
from collections import defaultdict
from dataclasses import replace

from .context import address
from .hybrid import fuse, key
from .ranking import STOP, bm25_scores, tokens
from ..workspace import is_test

# Limit optional lines without requiring a tokenizer download in the agent.
HINT_CHARS = 580
STRONG = {"frame", "API", "options"}


def _calls(index, issue):
    """Lite's exact issue calls. Ignore ambiguous names and test-only matches."""
    # A class declaration with a base list and a def signature are not invocations.
    examples = re.sub(r"\b(?:class|def)\s+[A-Za-z_]\w*\s*\(", "", issue[:12000])
    for symbol in dict.fromkeys(re.findall(r"\b([\w.]+)\s*\(", examples)):
        name = symbol.split(".")[-1]
        if len(name.strip("_")) < 4:
            continue
        matches = [h for h in index.names.get(name, ()) if not is_test(h["path"])]
        if len(matches) == 1:
            yield key(matches[0])


def _neighbors(index, seeds, paths):
    """A single call edge inside the same file. Never guess between duplicate names."""
    by_name = defaultdict(list)
    calls = {}
    for h, _, _, names in index.entries:
        if h["path"] in paths and h["symbol"] != "<module>":
            by_name[h["path"], h["symbol"].split(".")[-1]].append(key(h))
            calls[key(h)] = names
    near = set()
    for caller, names in calls.items():
        for name in sorted(names):
            targets = by_name[caller[0], name]
            if len(targets) != 1:
                continue
            if caller in seeds:
                near.add(targets[0])
            if targets[0] in seeds:
                near.add(caller)
    return near - seeds


def _rescan(index, issue, paths):
    """Score function bodies in likely files after removing repeated file/class names."""
    title = set(tokens(issue.splitlines()[0])) - STOP
    narrative = set(tokens(issue[:5000])) - STOP
    words = " ".join(sorted(narrative))
    by_file = defaultdict(list)
    for item in index.items:
        if item.path not in paths or item.symbol == "<module>":
            continue
        if re.match(r"\s*(?:async\s+)?def\s+", item.text):
            by_file[item.path].append(item)
    signal = {}
    for path, items in by_file.items():
        local = [replace(s, path="", symbol=s.symbol.split(".")[-1]) for s in items]
        scores = bm25_scores(local, words)
        for s, snippet, score in zip(items, local, scores):
            matched = set(tokens(snippet.text)) & narrative
            if not matched or not (matched & title or set(tokens(snippet.symbol)) & matched):
                continue
            # Saturate lexical scores; long issues should not swamp exact locations.
            value = score / (score + 12) + 0.08 * min(3, len(title & matched))
            signal[s.path, s.symbol, s.start_line] = value
    return signal


def rerank(index, issue, lite, hybrid, trace=True):
    """Return the internal top eight, supplemental locations and exact first-turn text."""
    paths = list(dict.fromkeys(h["path"] for h in hybrid[:8] + lite[:3]))[:6]
    direct = list(dict.fromkeys(_calls(index, issue))) if trace else []
    explicit_classes = {(p, name) for p, name, _ in direct}
    seeds = {key(h) for h in hybrid[:3]} | set(direct)
    near = _neighbors(index, seeds, paths) if index.links else set()
    local = _rescan(index, issue, paths) if index.focus else {}
    raw = {key(h): h for h in hybrid}
    lite_ranks = {key(h): i for i, h in enumerate(lite[:8], 1)}
    pool = set(raw) | set(lite_ranks) | set(direct) | near | set(local)
    title = set(re.findall(r"\b[A-Za-z_]\w*", issue.splitlines()[0]))
    identifiers = set(re.findall(r"\b[A-Za-z_]\w*", issue[:8000]))
    results = []
    for item in index.items:
        k = item.path, item.symbol, item.start_line
        if k not in pool or item.symbol == "<module>":
            continue
        h = raw.get(k, index.details[id(item)])
        reason = h.get("why", "local")
        score = h.get("score", 0.0)
        cls, _, name = item.symbol.rpartition(".")
        is_class = item.text.lstrip().startswith("class ")
        # Prefer concrete definitions over containers. Keep class-only fixes searchable.
        if is_class and reason != "name~":
            score *= 0.28
        elif reason == "constructor":
            score -= 0.25 if (item.path, cls) in explicit_classes else 1.12
        if k in lite_ranks:
            score += 0.62 / (1 + 0.24 * (lite_ranks[k] - 1))
        score += 0.85 * local.get(k, 0)
        if not is_class:
            if cls and cls in title:
                score += 0.35
            if name in identifiers and len(name.strip("_")) >= 4 and name not in STOP:
                score += 0.7 if name in title else 0.34
            if k in direct:
                score += 0.95
                if reason not in STRONG:
                    reason = "issue call"
            elif k in near and k in local:
                score += 0.48
                if reason not in STRONG:
                    reason = "linked"
        # Stack frames already include the source and symbol match. Reapplying
        # name and call bonuses can bury the innermost frame beneath wrappers.
        if reason == "frame" and h["score"] >= 2.6:
            score = h["score"] + 0.3
        if reason == "options":
            score += 0.35
        if score > 0:
            results.append(h | {"score": round(score, 5), "why": reason})
    results.sort(key=lambda h: (-h["score"], key(h)))
    # Don't let a class container occupy another primary slot alongside its method.
    parents = {(h["path"], h["symbol"].rpartition(".")[0]) for h in results[:8] if "." in h["symbol"]}
    results.sort(key=lambda h: (h["path"], h["symbol"]) in parents and h["why"] != "name~")
    top = results[:8] or hybrid[:8]
    first = top[:3]
    seen = {key(h) for h in first}
    lines = [f"{address(h)} [{h['why']}]" for h in first]
    extras = []
    by_key = {key(h): h for h in results}
    protected = [key(h) for h in hybrid[:3] if h["why"] in STRONG]
    for keys, reason in ((protected, "Hybrid"), (direct, "issue call"), (list(lite_ranks)[:3], "Lite"),
                         ([key(h) for h in results if key(h) in near], "linked"),
                         ([key(h) for h in top[3:]], "alternative")):
        for k in keys:
            if len(extras) >= 2 or k in seen or k not in by_key:
                continue
            h = by_key[k]
            if (h["path"], h["symbol"]) in parents:
                continue
            line = f"Also check {address(h)} [{reason}]"
            if len("\n".join(lines + [line])) <= HINT_CHARS:
                lines.append(line)
                extras.append(h | {"why": reason})
                seen.add(k)
    return top, extras, "\n".join(lines)


def initial(index, issue, trace=True):
    lite = index.find(issue, k=32)
    hybrid = fuse(index, issue, lite, trace, k=32)
    return rerank(index, issue, lite, hybrid, trace)
