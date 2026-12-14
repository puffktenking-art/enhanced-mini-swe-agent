"""Recognize a reported Python protocol error at a project-backed operation in a probe."""
import ast
import re

from .qualification import FRAME_RE, EXC_LINE_RE

P21_PROMPT = """
Check the root cause against the public API. Include a relevant boundary or side effect
in the same probe. Preserve diagnostics. If inconclusive, change the hypothesis instead
of rephrasing probes, or submit your best supported patch within budget."""

# Only override a setup rejection for an actual operation, never a generic setup crash.
# Matching the reported type name allows a version suffix in historical repository names.
def normalized(text):
    return re.sub(r"(?<=[a-z])\d+\b", "", text.lower())


def matches_issue(issue, body, result, packages):
    if result.get("status") != "fail" or not packages:
        return False
    output = result.get("output") or ""
    frames = FRAME_RE.findall(output)
    errors = EXC_LINE_RE.findall(output)
    if not frames or not errors or frames[-1][0] != "probe.py" or frames[-1][2].strip() != "<module>":
        return False
    exc, message = errors[-1]
    if exc != "TypeError":
        return False
    pattern = r"['\x22](\w+)['\x22] (?:object )?is not (iterable|subscriptable|an iterator)"
    match = re.search(pattern, message)
    if not match or not any(
        kind == exc and (other := re.search(pattern, detail))
        and normalized(other[1]) == normalized(match[1]) and other[2] == match[2]
        for kind, detail in EXC_LINE_RE.findall(issue)
    ):
        return False
    line = int(frames[-1][1])
    bound = set()
    def project_value(node):
        if isinstance(node, ast.Name):
            return node.id in bound
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            return project_value(node.value)
        if isinstance(node, ast.Call):
            return project_value(node.func)
        return False

    for stmt in ast.parse(body).body:
        if stmt.lineno <= line <= stmt.end_lineno:
            if not isinstance(stmt, (ast.Assert, ast.Assign, ast.AnnAssign, ast.Expr)):
                return False
            for node in ast.walk(stmt):
                if match[2] == "subscriptable" and isinstance(node, ast.Subscript) and project_value(node.value):
                    return True
                if isinstance(node, ast.Compare) and match[2] == "iterable":
                    if any(isinstance(op, (ast.In, ast.NotIn)) and project_value(rhs)
                           for op, rhs in zip(node.ops, node.comparators)):
                        return True
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
                    ops = {"iterable": {"iter", "list", "tuple", "set"}, "an iterator": {"next"}}
                    if node.func.id in ops.get(match[2], ()) and project_value(node.args[0]):
                        return True
            return False
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for item in stmt.names:
                module = stmt.module if isinstance(stmt, ast.ImportFrom) else item.name
                name = item.asname or item.name.split(".")[0]
                if module and module.split(".")[0] in packages:
                    bound.add(name)
                else:
                    bound.discard(name)
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    if project_value(stmt.value):
                        bound.add(target.id)
                    else:
                        bound.discard(target.id)
    return False
