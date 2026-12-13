"""Recognize self-contained checks within the native agent's public bash interface."""

import ast
import hashlib
import re
import shlex

PYTHON = r"python(?:\d+(?:\.\d+)*)?"
TEST_RUNNER = r"(?:pytest|py\.test|unittest|runtests(?:\.py)?|tox|nosetests)"
INVOCATION = r"(?:^|&&|\|\||[;\n])\s*(?:\./)?"
CHECK = re.compile(INVOCATION + rf"(?:{PYTHON}\s+(?:-m\s+)?)?{TEST_RUNNER}\b")
PYTHON_RUN = re.compile(INVOCATION + PYTHON + r"(?=\s|$)")
TESTBED = re.compile(r"^cd\s+(?:/testbed|'/testbed'|\"/testbed\")\s*(?:&&\s*|\n\s*)")
INLINE = re.compile(PYTHON + r"""\s+-c\s+(?:'[^']*'|"[^"$\x60\\]*")""")
HEREDOC = re.compile(PYTHON + r"""(?:\s+-)?[ \t]*<<[ \t]*(['"])(\w+)\1[ \t]*\n(.*?)\n\2""", re.S)
GIT_DIFF = re.compile(r"git diff(?: HEAD)?(?: --(?: [\w./-]+)+)?")
FOCUSED_TEST = re.compile(
    rf"""(?:{PYTHON} -m )?(?:pytest|py\.test|unittest) (?:[\w:./=\[\] -]|'[\w.:() -]+'|"[\w.:() -]+")+"""
)
NO_EXECUTION = re.compile(r"(?:^| )(?:--co|--collect-?only|--fixtures|--help|--version|-h)(?: |$)")


def check_id(command: str) -> str:
    return "check-" + hashlib.sha256(command.encode()).hexdigest()[:16]


def _inline_source(command: str) -> str:
    if doc := HEREDOC.fullmatch(command):
        return doc[3]
    if re.match(PYTHON + r"\s+-c\s", command):
        # Only used with a previously recognized invocation or shlex.quote'd C_CHECK.
        return shlex.split(command)[-1]
    return ""


def probe_line(command: str, line: int) -> str:
    """Recover the line Python omits from a traceback for stdin or -c."""
    lines = _inline_source(command).splitlines()
    return lines[line - 1].strip()[:200] if 0 < line <= len(lines) else ""


def _artifact(expr: ast.expr, names: dict[str, str]) -> str:
    """Track simple local aliases for code and patch text, without evaluating Python."""
    if isinstance(expr, ast.Name):
        return names.get(expr.id, "")
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return "path" if expr.value.endswith((".py", ".diff", ".patch", "patch.txt")) else ""
    if isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Name) and expr.func.id in {"Path", "open"} and expr.args:
            return _artifact(expr.args[0], names)
        if isinstance(expr.func, ast.Attribute):
            method = expr.func.attr
            if method == "getsource":
                return "text"
            value = _artifact(expr.func.value, names)
            if value == "path" and method in {"read", "read_text", "read_bytes"}:
                return "text"
            if value == "text" and method in {"startswith", "endswith", "strip", "splitlines"}:
                return "text"
    if isinstance(expr, ast.Compare) and any(_artifact(v, names) == "text" for v in (expr.left, *expr.comparators)):
        return "text"
    if isinstance(expr, ast.BoolOp) and all(_artifact(v, names) == "text" for v in expr.values):
        return "text"
    return ""


def _expects_exception(node: ast.Try) -> bool:
    """A broad catch followed by deliberate failure on success can encode the old bug.

    Preserve explicit negative tests such as pytest.raises or except ValueError.
    A deliberately raised AssertionError is not proof of the intended API contract.
    """
    def broad(exc: ast.expr | None) -> bool:
        if isinstance(exc, ast.Tuple):
            return any(broad(item) for item in exc.elts)
        return exc is None or isinstance(exc, ast.Name) and exc.id in {"Exception", "BaseException"}

    def fails(stmt: ast.stmt) -> bool:
        if isinstance(stmt, ast.Assert):
            return isinstance(stmt.test, ast.Constant) and not stmt.test.value
        if isinstance(stmt, ast.Raise):
            cls = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
            return isinstance(cls, ast.Name) and cls.id == "AssertionError"
        return False

    if not any(broad(handler.type) and not any(isinstance(s, ast.Raise) for s in handler.body)
               for handler in node.handlers):
        return False
    return any(fails(s) for s in node.orelse) or (len(node.body) > 1 and fails(node.body[-1]))


def probe_kind(command: str, *, filter_probes: bool = True) -> str:
    """Classify recognized probes conservatively. Never execute their source here."""
    if CHECK.match(command):
        return "repository"
    tree = ast.parse(_inline_source(command))
    if filter_probes and any(_expects_exception(stmt) for stmt in ast.walk(tree) if isinstance(stmt, ast.Try)):
        return "exception_probe"
    tests = [node.test for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    if not tests or all(isinstance(t, ast.Constant) and t.value for t in tests):
        return "trivial"
    names: dict[str, str] = {}
    static = 0
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            kind = _artifact(stmt.value, names)
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = kind
        if isinstance(stmt, ast.Assert) and _artifact(stmt.test, names) == "text":
            static += 1
    if static == len(tests):
        return "source_only"
    if all(isinstance(t, ast.Call) and isinstance(t.func, ast.Name)
           and t.func.id in {"isinstance", "callable", "hasattr", "bool"} for t in tests):
        return "shape_only"
    return "example"


def replayable_check(command: str) -> tuple[str, bool]:
    """Return the literal invocation and whether the agent explicitly selected it."""
    body = TESTBED.sub("", command.strip(), count=1)
    first, _, rest = body.partition("\n")
    marked = first.strip() == "# C_CHECK"
    if marked:
        body = TESTBED.sub("", rest.strip(), count=1)
    if FOCUSED_TEST.fullmatch(body) and ("::" in body or ".py" in body) and not NO_EXECUTION.search(body):
        return body, marked
    if doc := HEREDOC.fullmatch(body):
        # An earlier delimiter would make the remainder shell commands.
        if doc[2] in doc[3].splitlines():
            return "", marked
        source = doc[3]
    elif INLINE.fullmatch(body):
        source = shlex.split(body)[-1]
    else:
        return "", marked
    try:
        program = ast.parse(source)
    except (SyntaxError, ValueError):
        return "", marked
    return (body if any(isinstance(n, ast.Assert) for n in ast.walk(program)) else ""), marked


def separate_checks(command: str) -> tuple[str, str] | None:
    """A trailing diff or test can mask an earlier nonzero exit in an otherwise successful shell."""
    body = TESTBED.sub("", command.strip(), count=1)
    doc = HEREDOC.match(body)
    if not doc or not body[doc.end():].startswith("\n"):
        return None
    follow = TESTBED.sub("", body[doc.end():].strip(), count=1)
    if not (GIT_DIFF.fullmatch(follow.removesuffix(" > patch.txt"))
            or (FOCUSED_TEST.fullmatch(follow) and not NO_EXECUTION.search(follow))):
        return None
    if literal := replayable_check(doc[0])[0]:
        return literal, follow
    return None
