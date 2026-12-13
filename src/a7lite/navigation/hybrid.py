"""Optional initial B4.2 ranker: local high recall, three short navigation hints."""
import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath

from .context import address, linked
from .ranking import Snippet, bm25_scores, issue_hint_scores, tokens
from ..workspace import is_test

FRAME = re.compile(r"""File ["']([^"']+\.py)["'], line (\d+)(?:, in ([\w.]+))?|([\w./\\-]+\.py)(?:[^\S\n]*: *|[^\w\n]? at line )(\d+)""")
WORD = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
QUOTED = re.compile(r"""['"\x60]([A-Za-z_][\w.-]{1,50})['"\x60]""")


def key(h):
    return h["path"], h["symbol"], h["start"]


def _frames(issue, paths):
    """Discard ambiguous basenames, including unrelated __init__.py frames."""
    files = defaultdict(list)
    for p in paths:
        files[PurePosixPath(p).name].append(p)
    by_path = defaultdict(list)
    for n, m in enumerate(FRAME.finditer(issue)):
        p, line, symbol, other, number = m.groups()
        p = (p or other).replace("\\", "/")
        matches = files[p.split("/")[-1]]
        exact = [s for s in matches if ("/" + p).endswith("/" + s.removeprefix("src/"))]
        if len(exact or matches) == 1:
            by_path[(exact or matches)[0]].append((int(line or number), symbol, n))
    return by_path


def _contrasts(issue):
    """Look for a failing value contrasted with multiple working examples on one line."""
    for line in issue[:12000].splitlines():
        sides = re.split(r"\b(?:works?|succeeds?|passes?|unlike|whereas|but|instead of)\b",
                         line, maxsplit=1, flags=re.I)
        if len(sides) == 2:
            left, right = (set(QUOTED.findall(s)) for s in sides)
            if left and right and not left & right and max(len(left), len(right)) >= 2:
                yield (left, right) if len(left) > len(right) else (right, left)


def _option_check(fn, contrasts):
    if not contrasts:
        return False
    for node in ast.walk(fn):
        if not isinstance(node, ast.Compare):
            continue
        for op, rhs in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(rhs, (ast.List, ast.Tuple, ast.Set)):
                values = {s.value for s in rhs.elts if isinstance(s, ast.Constant)}
                if any(len(values & examples) >= 2 and not values & other for examples, other in contrasts):
                    return True
    return False


def _source_units(index, contrasts):
    """Original B-style 160-line definitions and actual module statements, never whole-file hits."""
    items, kinds, imports, options = [], {}, defaultdict(set), set()
    for path, source in index.files.items():
        if not path.endswith(".py") or is_test(path):
            continue
        try:
            tree = ast.parse(source)
        except (SyntaxError, RecursionError, ValueError):
            continue
        lines = source.splitlines()

        def add(n, name, kind):
            start, end = n.lineno, n.end_lineno
            items.append(Snippet(path, name, start, end, "\n".join(lines[start-1:min(start+159, end)])))
            kinds[path, name, start] = kind
            if kind in ("function", "method") and _option_check(n, contrasts):
                options.add((path, name, start))

        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(n, n.name, "function")
            elif isinstance(n, ast.ClassDef):
                add(n, n.name, "class")
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        add(m, n.name + "." + m.name, "method")
            elif isinstance(n, (ast.ImportFrom, ast.Import)):
                if isinstance(n, ast.ImportFrom):
                    parent = list(PurePosixPath(path).parts[:-n.level]) if n.level else []
                    module = ".".join([*parent, *([n.module] if n.module else [])])
                    names = [module] + [f"{module}.{a.name}".strip(".") for a in n.names]
                else:
                    names = [a.name for a in n.names]
                for name in names:
                    rel = name.replace(".", "/")
                    for target in (rel+".py", rel+"/__init__.py", "src/"+rel+".py", "src/"+rel+"/__init__.py"):
                        if target in index.files and target != path:
                            imports[path].add(target)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.Expr)) and isinstance(n.value, ast.Call):
                add(n, "<module>", "statement")
    return items, kinds, imports, options


def _local_rank(index, issue, trace):
    units, kinds, imports, options = _source_units(index, list(_contrasts(issue)))
    frames = _frames(issue, {s.path for s in units}) if trace else {}
    head = issue.partition("\n")[0]
    named = set(WORD.findall(head)) | set(QUOTED.findall(issue[:1500]))
    calls = set(re.findall(r"\b([\w.]+)\s*\(", issue[:2500]))
    # A title can spell a class as separate words. Only follow a real call to a unique class.
    title = " " + " ".join(tokens(head)) + " "
    constructors = set()
    for c in calls:
        cls = c.split(".")[-1]
        if len(index.names.get(cls, ())) != 1 or len(cls) < 4:
            continue
        if cls in named or " " + " ".join(tokens(cls)) + " " in title:
            constructors.add(cls + ".__init__")
    qualified = {".".join(s.split(".")[-2:]) for s in named | calls if "." in s}
    # Only back off from versioned identifiers if no exact definition exists.
    stems = {re.sub(r"\d+$", "", w) for w in named if re.fullmatch(r"[A-Z]\w{4,}?\d+", w)
             and not index.names.get(w)}
    lexical = bm25_scores(units, issue)
    hints = issue_hint_scores(units, issue)
    ranked = []
    for unit, base, hint in zip(units, lexical, hints):
        path, name, line, end = unit.path, unit.symbol, unit.start_line, unit.end_line
        kind = kinds[path, name, line]
        score = base + hint
        reason = "lex"
        if any(line <= lineno <= end for lineno, _, _ in frames.get(path, ())):
            score += 80
        boost = 0
        if name in qualified:
            boost, reason = 3.0, "API"
        elif (path, name, line) in options:
            boost, reason = 2.2, "options"
        elif name in constructors:
            boost, reason = 1.5, "constructor"
        elif name in stems and kind == "class" and len(index.names[name]) == 1:
            boost, reason = 1.7, "name~"
        elif name in named and ("_" in name or any(c.isupper() for c in name[1:])):
            boost, reason = 0.65, "name"
        if kind in ("method", "function"):
            for lineno, symbol, seq in frames.get(path, ()):
                inside = line <= lineno <= end
                matched = symbol and name.split(".")[-1] == symbol.split(".")[-1]
                if inside or matched:
                    strength = (2.6 if inside and matched else 1.7 if inside else 0.75) + min(seq, 20)*0.04
                    # Follow the innermost same-name call when wrappers forward to another class.
                    if inside and matched and any(s == symbol and i < seq for _, s, i in frames[path]):
                        strength += 0.75
                    if strength > boost:
                        boost, reason = strength, "frame"
        if score or boost:
            ranked.append((score, boost, dict(path=path, symbol=name, start=line, end=end, why=reason)))
    ranked.sort(key=lambda row: (-row[0], key(row[2])))
    return ranked, imports


def locate(index, issue, trace=True, k=8):
    """Fuse two local rankings. Strong source locations can enter outside the first 32."""
    if not issue.strip():
        raise ValueError("Empty query")
    lite = index.find(issue, k=32)
    return fuse(index, issue, lite, trace, k)


def fuse(index, issue, lite, trace=True, k=8):
    """Reuse the same Lite ranking across offline variants."""
    ranked, imports = _local_rank(index, issue, trace)
    scores, items = defaultdict(float), {}
    defined = {s.path for s in index.items if s.symbol != "<module>"}
    for rank, h in enumerate(lite, 1):
        # A file-wide pseudo-symbol cannot localize a function.
        if h["symbol"] == "<module>" and h["path"] in defined:
            continue
        items[key(h)] = h | {"why": "lite"}
        scores[key(h)] += 1.0 / (1 + 0.28*(rank-1))
    for rank, (_, signal, h) in enumerate(ranked, 1):
        if rank > 32 and not signal:
            continue
        items[key(h)] = h
        scores[key(h)] += 1.0 / (1 + 0.28*(rank-1)) + signal
    if index.links:
        seeds = [items[t] for t in sorted(scores, key=lambda t: (-scores[t], t))[:3]]
        support = {p for h in seeds for p in imports[h["path"]]}
        near = {(e.target.path, e.target.symbol, e.target.line) for e in linked(index.files, seeds)}
        for t in scores:
            if t in near:
                scores[t] += 0.18
            if t[0] in support:
                scores[t] += 0.05
    return [items[t] | {"score": round(scores[t], 5)}
            for t in sorted(scores, key=lambda t: (-scores[t], t))[:k]]


def render(hits):
    """Repeat neither source text nor long graph edges. Every displayed range is readable."""
    return "\n".join(f"{address(h)} [{h['why']}]" for h in hits[:3])
