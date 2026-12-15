"""Bounded test selection and snapshot comparison based on local execution evidence."""
import ast
import re
from dataclasses import dataclass

from .revision import probe_frame


def _first_expectation(body):
    """Only match simple, deterministic assertions after identical straight-line setup."""
    statements = ast.parse(body).body
    for i, statement in enumerate(statements):
        if not isinstance(statement, ast.Assert):
            continue
        if any(not isinstance(n, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign))
               for n in statements[:i]):
            return None
        test = statement.test
        if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)
                and isinstance(test.comparators[0], ast.Constant)
                and type(test.comparators[0].value) in (int, float)):
            subject, expected = test.left, ("number", test.comparators[0].value)
        elif (isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute)
              and test.func.attr == "isnan" and len(test.args) == 1 and not test.keywords):
            subject, expected = test.args[0], ("nan", None)
        else:
            return None
        setup = tuple(ast.dump(n) for n in statements[:i])
        return (setup, ast.dump(subject)), expected, statement.lineno
    return None


def outdated_probe(old, old_base, new, new_base):
    """Recognize an old test asserting the original symptom while failing later."""
    if old_base.get("status") != "fail" or new_base.get("status") != "fail":
        return False
    a, b = _first_expectation(old), _first_expectation(new)
    if not a or not b or a[0] != b[0] or {a[1][0], b[1][0]} != {"number", "nan"}:
        return False
    old_line, _ = probe_frame(old_base)
    new_line, _ = probe_frame(new_base)
    return old_line is not None and old_line > a[2] and new_line == b[2]


def _added_lines(diff):
    added = {}
    path = None
    number = None
    for text in diff.splitlines():
        if text.startswith("+++ b/"):
            path, number = text.removeprefix("+++ b/"), None
        elif hunk := re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", text):
            number = int(hunk[1])
        elif path and number is not None:
            if text.startswith("+"):
                added.setdefault(path, set()).add(number)
            if text.startswith(("+", " ")):
                number += 1
    return added


@dataclass(frozen=True)
class Boundary:
    path: str
    symbol: str
    line: int
    expression: str
    number: int | float
    options: tuple[str, ...]

    def message(self):
        options = ", ".join(self.options)
        extra = f" Check a meaningful zero or no-effect setting of {options} if applicable." if options else ""
        return (f"{self.path}:{self.line} in {self.symbol}: {self.expression}. "
                f"Exercise the public operation exactly at {self.number} and on the affected side. "
                "Check both scalar and vector inputs if the API supports them." + extra)


def boundary_risk(files, diff):
    """Prioritize a changed numeric comparison that directly depends on an API argument."""
    choices = []
    for path, changed in _added_lines(diff).items():
        if not path.endswith(".py") or path not in files:
            continue
        try:
            tree = ast.parse(files[path])
        except SyntaxError:
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = fn.args.posonlyargs + fn.args.args
            params = {a.arg for a in args} | {a.arg for a in fn.args.kwonlyargs}
            defaults = list(zip(args[len(args)-len(fn.args.defaults):], fn.args.defaults))
            defaults += list(zip(fn.args.kwonlyargs, fn.args.kw_defaults))
            options = tuple(a.arg for a, x in defaults
                            if isinstance(x, ast.Constant) and type(x.value) in (int, float))[:4]
            for node in ast.walk(fn):
                if not isinstance(node, ast.Compare) or node.lineno not in changed:
                    continue
                if not any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq)) for op in node.ops):
                    continue
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                if not names & params:
                    continue
                for value in [node.left, *node.comparators]:
                    if isinstance(value, ast.Constant) and type(value.value) in (int, float):
                        risk = Boundary(path, fn.name, node.lineno, ast.unparse(node)[:100], value.value, options)
                        choices.append((value.value != 0, risk))
    return max(choices, key=lambda item: item[0])[1] if choices else None


def _calls(tree, symbol):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and ((isinstance(n.func, ast.Attribute) and n.func.attr == symbol)
                 or (isinstance(n.func, ast.Name) and n.func.id == symbol))]


def _scalar_keywords(call):
    return {kw.arg: kw.value.value for kw in call.keywords if kw.arg
            and isinstance(kw.value, ast.Constant) and type(kw.value.value) in (int, float, str, bool)}


def issue_settings(risk, probes):
    for body in probes:
        calls = _calls(ast.parse(body), risk.symbol)
        for call in sorted(calls, key=lambda n: n.lineno):
            settings = _scalar_keywords(call)
            if settings:
                return settings
    return {}


def mentions_boundary(risk, kind, body, files, settings):
    """Conservative static hint, not a coverage measurement."""
    if kind == "pytest":
        spec = body.split(" -k ", 1)[0].strip("'\" ")
        parts = spec.split("::")
        if len(parts) < 2 or parts[0] not in files:
            return False
        name = parts[-1].split("[", 1)[0]
        try:
            tree = ast.parse(files[parts[0]])
        except SyntaxError:
            return False
        matches = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
        if len(matches) != 1:
            return False
        tree = matches[0]
    else:
        tree = ast.parse(body)
    nodes = list(ast.walk(tree))
    return (any(isinstance(n, ast.Constant) and type(n.value) in (int, float) and n.value == risk.number
                for n in nodes)
            and any(settings.items() <= _scalar_keywords(call).items() for call in _calls(tree, risk.symbol)))


def comparable_incumbent(history, evidence, active):
    """Recover a tested patch only on explicit same-suite dominance."""
    current = evidence.by_sha.get(active, {})
    strong = {"FIXED", "CONTROL_PASS"}
    candidates = []
    for ordinal, (version, sha) in enumerate(history):
        rows = evidence.by_sha.get(sha, {})
        if evidence.snapshot_summary(sha)["status"] != "VERIFIED":
            continue
        if any(row["classification"] in strong
               and rows.get(spec, {}).get("classification") != row["classification"]
               for spec, row in current.items()):
            continue
        losses = sum(
            row["classification"] in {"REGRESSION", "PATCH_FAILURE"}
            and rows.get(spec, {}).get("classification") in strong
            for spec, row in current.items()
        )
        if losses:
            candidates.append((losses, ordinal, version))
    return max(candidates)[2] if candidates else None
