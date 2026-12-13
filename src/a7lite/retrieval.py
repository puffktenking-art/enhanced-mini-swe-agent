"""Issue clues, symbol search, BM25 and lazy one-hop AST links. No network."""
import ast
import math
import re
from collections import Counter, defaultdict
from .workspace import is_test


def clues(issue):
    frames = re.findall(r'File "([^"]+\.py)", line (\d+), in ([\w.]+)', issue)
    symbols = list(dict.fromkeys(re.findall(r"\b[A-Za-z_]\w*(?:\.\w+)+(?=\s*\(|[^\w.]|$)", issue)))
    return {"title": issue.splitlines()[0][:220], "symbols": symbols[:10], "frames": frames[-10:]}


def words(text):
    for token in re.findall(r"[a-zA-Z_]\w*", text.lower()):
        if len(token) >= 3:
            yield token
            if "_" in token:
                yield from (part for part in token.split("_") if len(part) > 2)


def symbols(tree, prefix=""):
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + node.name
            yield name, node
            if isinstance(node, ast.ClassDef):
                yield from symbols(node, name + ".")


class Index:
    def __init__(self, files):
        self.entries, self.names, self.freq = [], defaultdict(list), Counter()
        for path, source in files.items():
            if not path.endswith(".py"):
                continue
            try:
                tree = ast.parse(source)
            except (ValueError, SyntaxError, RecursionError):
                continue
            lines = source.splitlines()
            for name, node in [("<module>", tree), *symbols(tree)]:
                start = getattr(node, "lineno", 1)
                end = getattr(node, "end_lineno", len(lines))
                limit = 25 if isinstance(node, (ast.Module, ast.ClassDef)) else 180
                sample = "\n".join(lines[start - 1:min(end, start - 1 + limit)])
                tf = Counter(words(path + " " + name + " " + sample))
                self.freq.update(tf.keys())
                info = dict(path=path, symbol=name, start=start, end=end)
                links = set()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for call in ast.walk(node):
                        if isinstance(call, ast.Call):
                            fn = call.func
                            if isinstance(fn, (ast.Name, ast.Attribute)):
                                links.add(fn.id if isinstance(fn, ast.Name) else fn.attr)
                self.names[name.split(".")[-1]].append(info)
                self.entries.append((info, tf, sum(tf.values()), links))
        self.avg = max(1, sum(row[2] for row in self.entries) / max(1, len(self.entries)))

    def find(self, query, tests=False, k=5):
        keys = set(words(query))
        weights = {w: math.log((len(self.entries)+1)/(self.freq[w]+0.5)) for w in keys}
        hints = clues(query)
        explicit = set(re.findall(r"[\w.]+", query))
        found = []
        for info, tf, length, _ in self.entries:
            if tests != is_test(info["path"]):
                continue
            symbol = info["symbol"]
            score = sum(weights[w]*tf[w]*2.2/(tf[w]+1.2*(0.25+0.75*length/self.avg))
                        for w in keys.intersection(tf))
            why = "BM25"
            if symbol in explicit or symbol in hints["symbols"]:
                score += 90 if "." in symbol else 50
                why = "exact symbol"
            elif symbol.split(".")[-1] in explicit:
                score += 35
                why = "method"
            if any(file.endswith(info["path"]) and name == symbol.split(".")[-1]
                   for file, _, name in hints["frames"]):
                score += 50
                why += " + traceback"
            if info["path"] in query:
                score += 8
            if score:
                found.append(info | {"score": round(score, 3), "why": why})
        return sorted(found, key=lambda x: (-x["score"], x["path"], x["start"]))[:k]

    def related(self, path, symbol):
        selected = next((r for r in self.entries if r[0]["path"] == path and r[0]["symbol"] == symbol), None)
        if not selected:
            raise ValueError("Use exact indexed file and qualified symbol")
        short = symbol.split(".")[-1]
        callees = [v for key in sorted(selected[-1]) for v in self.names.get(key, []) if not is_test(v["path"])]
        callers = [info for info, _, _, links in self.entries if short in links]
        return {kind: sorted(items, key=lambda row: row["path"] != path)[:6]
                for kind, items in (("possible_callers", callers), ("possible_callees", callees))}


def grep(files, query, tests=False):
    if not query.strip():
        raise ValueError("Empty query")
    token = query.casefold()
    result = []
    for path, src in files.items():
        if is_test(path) != tests:
            continue
        if token in path.casefold():
            result.append({"path": path})
        if token in src.casefold():
            for n, line in enumerate(src.splitlines(), 1):
                if token in line.casefold():
                    result.append({"path": path, "line": n, "text": line.strip()[:160]})
                if len(result) >= 15:
                    break
        if len(result) >= 15:
            break
    return result[:15]
