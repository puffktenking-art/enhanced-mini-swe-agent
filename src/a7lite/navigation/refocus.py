"""Bounded failure-guided lookup. Keep the initial ranking and prompt unchanged."""

import ast
from collections import deque

from ..workspace import is_test
from .context import FollowUp, address


class Refocus(FollowUp):
    def __init__(self, hits):
        super().__init__(hits)
        self.prior_paths = {h["path"] for h in hits}
        self.attempts = set()

    def locate(self, index, locations, probe, changed):
        if self.rounds >= 2:
            return []
        roots = []
        for path, line, _ in reversed(locations):
            path = path.replace("\\", "/").removeprefix("/testbed/").removeprefix("./")
            if path not in index.files or is_test(path):
                continue
            candidates = [
                h
                for h, *_ in index.entries
                if h["path"] == path and h["symbol"] != "<module>" and h["start"] <= line <= h["end"]
            ]
            if candidates:
                roots.append(min(candidates, key=lambda h: h["end"] - h["start"]))
        # With assertion-only failures, start from unambiguous calls in the probe.
        if not roots and probe:
            for node in ast.walk(ast.parse(probe)):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                matches = [h for h in index.names.get(name, ()) if not is_test(h["path"])]
                if len(matches) == 1 and (matches[0]["path"] in self.prior_paths or matches[0]["path"] in changed):
                    roots.append(matches[0])
        if not roots:
            return []
        key = lambda h: (h["path"], h["symbol"])
        signature = frozenset(map(key, roots))
        if signature in self.attempts:
            return []
        self.attempts.add(signature)
        links = {key(h): calls for h, _, _, calls in index.entries if not is_test(h["path"])}
        queue = deque((h, 0) for h in roots[:6])
        visited, ranked = set(), []
        while queue and len(visited) < 48:
            h, depth = queue.popleft()
            path, _symbol = k = key(h)
            if k in visited:
                continue
            visited.add(k)
            read = any(p == path and lo <= h["start"] and hi >= h["end"] for p, lo, hi in self.read)
            if k not in self.seen and not read and k not in index.children:
                priority = (depth == 0, path in changed, path in self.prior_paths, -depth)
                ranked.append((priority, h))
            if depth == 2:
                continue
            for called in sorted(links.get(k, ())):
                matches = [x for x in index.names.get(called, ()) if key(x) in links]
                if len(matches) == 1:
                    queue.append((matches[0], depth + 1))
                elif len(matches) > 1:
                    local = [x for x in matches if x["path"] == path]
                    if len(local) == 1:
                        queue.append((local[0], depth + 1))
        result = []
        for _, h in sorted(ranked, key=lambda row: row[0], reverse=True):
            if len(address(h)) > 200:
                continue
            result.append(address(h))
            self.seen.add(key(h))
            if len(result) == 2:
                break
        if result:
            self.rounds += 1
        return result
