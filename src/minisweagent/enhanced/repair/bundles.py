"""Locate independent public checks in a small, explicit subset of compound shell actions."""

import ast
import re

from .paired import PYTEST, READ_PATCH

DOCUMENT = re.compile(r"""python3?(?: -)? *<< *(['"])([A-Za-z_]\w{0,30})\1""")
VIEW = re.compile(r"""sed -n (?:'\d+,\d+p'|"\d+,\d+p"|\d+,\d+p) [\w./-]+\.py""")
SIDE_EFFECTS = {
    "write",
    "write_text",
    "write_bytes",
    "unlink",
    "remove",
    "open",
    "mkdir",
    "rmdir",
    "rename",
    "system",
    "popen",
    "run",
    "exec",
    "eval",
    "exit",
    "chdir",
    "chmod",
    "touch",
    "Popen",
    "rmtree",
}


def _public_assertion(source: str) -> bool:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return False
    if not any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in tree.body):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in SIDE_EFFECTS:
            return False
    return any(isinstance(node, ast.Assert) for node in tree.body)


def bundled_checks(command: str) -> tuple[str, ...]:
    """Only propose checks. Replay still requires C recognition and a disposable, tree-checked container."""
    if len(command) > 16000 or "\r" in command or "\0" in command:
        return ()
    lines = command.removeprefix("cd /testbed && ").strip("\n").split("\n")
    cursor = actions = 0
    inline = test = ""
    while cursor < len(lines):
        first = lines[cursor]
        cursor += 1
        if not first.strip():
            continue
        actions += 1
        if doc := DOCUMENT.fullmatch(first):
            try:
                end = lines.index(doc[2], cursor)
            except ValueError:
                return ()
            code = "\n".join(lines[cursor:end])
            if len(code) <= 3500 and _public_assertion(code):
                inline = first + "\n" + code + "\n" + doc[2]
            elif actions != 1:
                return ()
            cursor = end + 1
        elif len(first) <= 550 and PYTEST.fullmatch(first) and (".py" in first or "::" in first):
            test = first
        elif not READ_PATCH.fullmatch(first) and not VIEW.fullmatch(first):
            return ()
    return tuple(x for x in (inline, test) if x) if 1 < actions <= 5 else ()
