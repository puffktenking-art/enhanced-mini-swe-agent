"""A-Lite: render public evidence for one initial message, without executing examples."""
import ast
import re

from .models import IssueContext

MAX_CHARS = 440
_DIAGNOSTIC = re.compile(r"\b\w*(?:Warning|Error|Exception):\s*.+")
_SETUP = re.compile(r"^(?:pip |cd |python -m (?:pip|venv)|.*[/\\]activate\b|observe\b|traceback|returns?\b|run$)", re.I)


def _short(value: str, size: int) -> str:
    text = " ".join(value.split())
    if len(text) <= size:
        return text
    left = size * 2 // 3
    start = text[:left].rsplit(" ", 1)[0]
    end = text[-(size-left-3):].split(" ", 1)[-1]
    return start.rstrip() + " … " + end.lstrip()


def _example(issue: IssueContext) -> str:
    outputs = {e.start_line for e in issue.evidence if e.kind in {
        "expected", "actual", "expected_proposal", "expected_uncertain"
    }}
    for block in issue.code_blocks:
        if block.start_line in outputs or block.language.lower() not in {"", "py", "python", "python3"}:
            continue
        if len(block.code) > 8000:
            continue
        # Notebook examples can contain a traceback after the triggering statement.
        code = re.split(r"(?m)^(?:-{5,}\s*$|.*Traceback \(most recent call last\))", block.code, 1)[0]
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            continue
        for stmt in reversed(tree.body):
            if isinstance(stmt, (ast.Expr, ast.Assert, ast.Assign)) and any(
                isinstance(n, (ast.Call, ast.Compare, ast.Subscript, ast.Attribute)) for n in ast.walk(stmt)
            ):
                line = block.start_line + stmt.lineno - 1
                return f"L{line} " + _short(ast.get_source_segment(code, stmt) or "", 80)
    return ""


def _action(issue: IssueContext) -> str:
    for e in reversed(issue.evidence):
        if e.kind not in {"reproduction_step", "command"}:
            continue
        text = re.sub(r"^\d+[.)]\s*", "", e.text.strip()).split(" #")[0].strip("\x60 ")
        if not text or text.startswith(">") or _SETUP.search(text):
            continue
        return f"L{e.start_line} " + _short(text, 68)
    return ""


def _check(issue: IssueContext) -> str:
    if issue.expected == "unknown":
        return "Confirm expected output in source/tests before asserting it."
    if re.search(r"\b(?:\w*warnings?|stderr|stdout|logs?)\b", issue.actual, re.I):
        return "Confirm the trigger fires. Check side effects and retained diagnostics."
    if re.search(r"\b(?:path|directory|folder|package|load file|file not found)\b", issue.actual, re.I):
        return "Trace the first wrong path. Compare failing and working layouts."
    if re.search(r"\b(?:iterat\w+|iterable|generator|cursor|stream)\b", issue.expected, re.I):
        return "Check normal use, exhaustion and repeated use against the existing API."
    return "Compare the failing input with one nearby working case."


def brief(issue: IssueContext) -> str:
    """Quotes are untrusted data. Line references are to the original, unclipped issue."""
    rows = []
    check = "Check (suggestion) " + _check(issue)

    def add(label: str, text: str):
        if text and len("\n".join([*rows, label + " " + text, check])) <= MAX_CHARS:
            rows.append(label + " " + text)

    def first(kind):
        return next((e for e in issue.evidence if e.kind == kind), None)

    goal = first("expected") or first("expected_inferred")
    if goal:
        label = "Inferred" if goal.kind == "expected_inferred" else "Goal"
        lines = [line for line in issue.expected.splitlines() if line.strip() and not line.lstrip().startswith(("$ ", "> "))]
        target = lines[0] if lines else issue.expected
        if len(lines) > 1 and (target.endswith(":") or goal.end_line > goal.start_line):
            target += " " + lines[1]
        add(label, f"L{goal.start_line} " + _short(target, 108))
    else:
        add("Goal", "unknown")
    actual = first("actual")
    if actual and not any(e.start_line == actual.start_line and e.kind in {"expected_proposal", "expected_uncertain"}
                          for e in issue.evidence):
        diagnostic = _DIAGNOSTIC.search(issue.actual)
        message = diagnostic[0] if diagnostic else issue.actual
        line = next((e.start_line for e in issue.evidence if e.kind == "actual" and message in e.text), actual.start_line)
        add("Observed", f"L{line} " + _short(message, 86))
    example = _example(issue)
    action = _action(issue)
    add("Example", example)
    if not example or (action and len(action) <= 58):
        add("Step", action)
    if constraint := first("constraint"):
        add("Constraint", f"L{constraint.start_line} " + _short(constraint.text, 70))
    if uncertain := first("expected_uncertain") or first("expected_proposal"):
        add("Unconfirmed", f"L{uncertain.start_line} (verify before assuming)")
    if not example and (block := first("code")):
        add("See block", f"L{block.start_line}-{block.end_line}")
    return "\n".join([*rows, check])
