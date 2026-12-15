"""A public-test catalogue, observable checks and conditional coverage hints."""
import ast
import re
from pathlib import PurePosixPath

from ..retrieval import words
from ..workspace import is_test


def packages(files):
    return {PurePosixPath(p.removeprefix("src/")).parts[0].removesuffix(".py")
            for p in files if p.endswith(".py") and not is_test(p)}


def recommend(index, issue, hits, *, prefer_nearby=False):
    """A's proximity and title overlap, using B's original public test addresses."""
    names = {part for h in hits[:3] for part in h["symbol"].split(".")
             if len(part.strip("_")) >= 4 and part not in {"<module>", "main", "test", "self"}}
    title = set(words(issue.partition("\n")[0]))
    keys = set(words(issue[:1300]))
    modules = {}
    if prefer_nearby:
        for i, hit in enumerate(hits[:3]):
            modules.setdefault(PurePosixPath(hit["path"]).stem, 3 - i)
    found = []
    for info, tf, length, calls in index.entries:
        path, symbol = info["path"], info["symbol"]
        if not is_test(path) or not symbol.split(".")[-1].startswith("test_"):
            continue
        if not re.fullmatch(r"[\w./-]+\.py", path) or ".." in path or path.startswith(("-", "/", ".")):
            continue
        overlap = set(words(symbol)) - {"test", "tests"}
        refs = sum(1 for name in names if name in calls or name.lower() in tf)
        if not refs and not overlap & title:
            continue
        node = "::".join((path, *symbol.split(".")))
        score = (bool(refs), len(title & overlap), refs, len(keys & overlap), -length)
        if prefer_nearby:
            test_module = PurePosixPath(path).stem.removeprefix("test_").removeprefix("unittest_")
            score = (bool(refs), modules.get(test_module, 0), *score[1:])
        found.append((score, node))
    return [node for _, node in sorted(found, reverse=True)[:2]]


def validate_probe(body, allowed):
    tree = ast.parse(body)
    imports = {a.asname or a.name.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names
               if ((n.module or "") if isinstance(n, ast.ImportFrom) else a.name).split(".")[0] in allowed}
    # Propagate simple aliases/instances so assert len(result) and object.method() work.
    bound = set(imports)

    def refs(expr):
        return any(isinstance(n, ast.Name) and n.id in bound for n in ast.walk(expr))

    invoked = observed = False
    for stmt in tree.body:
        invoked |= any(isinstance(n, ast.Call) and refs(n.func) for n in ast.walk(stmt))
        if isinstance(stmt, ast.ClassDef) and (any(refs(b) for b in stmt.bases) or refs(stmt)):
            bound.add(stmt.name)
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and refs(stmt):
            bound.add(stmt.name)
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value and refs(stmt.value):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                bound.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        if isinstance(stmt, ast.Assert):
            t = stmt.test
            if isinstance(t, ast.Compare) and len(t.ops) == 1 and ast.dump(t.left) == ast.dump(t.comparators[0]):
                continue
            if isinstance(t, ast.BoolOp) and isinstance(t.op, ast.Or) and any(
                    isinstance(v, ast.Constant) and v.value for v in t.values):
                continue
            observed |= refs(t)
    if not invoked or not observed:
        raise ValueError("Call a project API and assert its observable result. Constants/self-comparisons do not count.")


def coverage_gap(patch, passing_bodies):
    """An added fallback on a configurable attribute needs a non-default case in the same issue probe."""
    added = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+") and not s.startswith("+++"))
    options = set(re.findall(r"""getattr\(\s*\w+,\s*['"](\w+)['"]""", added))
    if not options or not re.search(r"\b(default\w*|fallback|else|None)\b", patch, re.I):
        return ""
    for body in passing_bodies:
        if re.search(r"(?i)\b(?:class\s+Meta\b|setattr\s*\(|\w*(?:format|option|config)\w*\s*=(?!=))", body):
            return ""
        if any(re.search(rf"\b{re.escape(name)}\b", body) for name in options):
            return ""
    return "New option fallback. Check a non-default value in the same failing scenario, not just a separate control."
