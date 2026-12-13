"""Rank functions on the current checkout. Return addresses, never entire source blobs."""
import ast
import re
from collections import defaultdict

from ..retrieval import Index
from ..workspace import is_test
from .links import Anchor, _links
from .ranking import Snippet, _local_best, bm25_scores, issue_hint_scores, issue_location_scores


def address(h):
    return f"{h['path']}:{h['start']}-{h['end']} {h['symbol']}"


def linked(files, hits):
    anchors = {Anchor(h["path"], h["start"], h["symbol"]): i for i, h in enumerate(hits, 1)}
    edges = []
    for path in sorted({a.path for a in anchors if "." in a.symbol}):
        edges.extend(_links(path, ast.parse(files[path]), anchors))
    priorities = {"super": 0, "used by": 1, "reads base state": 2}
    seen = set(anchors)
    for edge in sorted(edges, key=lambda e: (priorities[e.reason], e.rank, e.target)):
        if edge.target not in seen:
            seen.add(edge.target)
            yield edge


class Navigation(Index):
    """Share one AST index with search, related and A's test catalogue."""

    def __init__(self, files, focus=True, links=True):
        super().__init__(files)
        self.files, self.focus, self.links = files, focus, links
        self.items, self.details, self.children = [], {}, defaultdict(list)
        lines_cache = {}
        for info, *_ in self.entries:
            path, symbol = info["path"], info["symbol"]
            if is_test(path):
                continue
            if path not in lines_cache:
                lines_cache[path] = files[path].splitlines()
            lines = lines_cache[path]
            start, end = info["start"], info["end"]
            text = "\n".join(lines[start-1:min(end, start+159)])
            item = Snippet(path, symbol, start, end, text)
            self.details[id(item)] = info
            self.items.append(item)
            if "." in symbol:
                self.children[path, symbol.rpartition(".")[0]].append(item)

    def find(self, query, tests=False, k=5):
        if tests:
            return super().find(query, tests=True, k=k)
        if not query.strip():
            raise ValueError("Empty query")
        scores = zip(bm25_scores(self.items, query), issue_hint_scores(self.items, query),
                     issue_location_scores(self.items, query))
        ranked = sorted(((sum(s), item, s) for item, s in zip(self.items, scores) if sum(s) > 0),
                        key=lambda t: (-t[0], t[1].path, t[1].start_line))
        results, seen = [], set()
        for score, item, (_, hint, frame) in ranked:
            why = "traceback" if frame else ("named" if hint >= 100 else "BM25")
            if self.focus and (pool := self.children.get((item.path, item.symbol))):
                winner = _local_best(pool, query)
                if winner:
                    item = winner[0]
                    why = "class → method"
            key = (item.path, item.symbol, item.start_line)
            if key in seen:
                continue
            results.append(self.details[id(item)] | {"score": round(score, 3), "why": why})
            seen.add(key)
            if len(results) >= k:
                break
        return results

    def related(self, path, symbol):
        result = super().related(path, symbol)
        if self.links:
            hits = [i for i, *_ in self.entries if (i["path"], i["symbol"]) == (path, symbol)]
            result["source_links"] = [vars(e.target) | {"reason": e.reason}
                                      for e in linked(self.files, hits)][:4]
        return result

    def initial(self, issue, trace):
        hits = self.find(issue, k=3)
        return self.format_initial(issue, trace, hits)

    def format_initial(self, issue, trace, hits):
        lines = [f"#{i} {address(h)} ({h['why']})" for i, h in enumerate(hits, 1)]
        extras = []
        if self.links:
            for e in linked(self.files, hits):
                a = e.target
                extras.append(f"#{e.rank} {e.reason}: {a.path}:{a.line} {a.symbol}")
                if len(extras) == 2:
                    break
        if trace:
            for call in dict.fromkeys(re.findall(r"\b([\w.]+)\s*\(", issue[:12000])):
                short = call.split(".")[-1]
                if len(short.strip("_")) < 4:
                    continue
                candidates = [x for x in self.names.get(short, ()) if not is_test(x["path"])]
                if len(candidates) == 1:
                    loc = address(candidates[0])
                    if not any(loc in line for line in lines):
                        extras.append("Issue call: " + loc)
                        break
        # Approximate character cap. Keep complete primary addresses even for long paths.
        for line in extras:
            if sum(map(len, lines)) + len(line) <= 720:
                lines.append(line)
        return hits, "\n".join(lines)


class FollowUp:
    def __init__(self, hits):
        self.seen = {(h["path"], h["symbol"]) for h in hits}
        self.read = []
        self.rounds = 0
        self.frames = set()

    def mark_read(self, path, start, count):
        self.read.append((path, start, start + min(count, 120) - 1))

    def suggest(self, index, locations):
        if self.rounds >= 2:
            return []
        added = []
        for path, line, symbol in reversed(locations):
            path = path.replace("\\", "/").removeprefix("/testbed/").removeprefix("./")
            if path not in index.files or is_test(path) or (path, line, symbol) in self.frames:
                continue
            self.frames.add((path, line, symbol))
            candidates = [i for i, *_ in index.entries if i["path"] == path
                          and i["start"] <= line <= i["end"] and i["symbol"] != "<module>"]
            if not candidates:
                continue
            anchor = min(candidates, key=lambda h: h["end"] - h["start"])
            related = index.related(path, anchor["symbol"])
            for h in [anchor, *related["possible_callers"], *related["possible_callees"]]:
                key = (h["path"], h["symbol"])
                if key in self.seen or is_test(h["path"]) or any(
                    p == h["path"] and lo <= h["end"] and hi >= h["start"] for p, lo, hi in self.read
                ):
                    continue
                self.seen.add(key)
                added.append(address(h))
                if len(added) == 3:
                    break
            if len(added) == 3:
                break
        if added:
            self.rounds += 1
        return added
