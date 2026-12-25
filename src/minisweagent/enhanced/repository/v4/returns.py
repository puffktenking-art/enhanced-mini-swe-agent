"""Point an added early return at result processing from the original method."""

import ast
import re
import textwrap
from collections.abc import Iterator

from ..retrieval import Snippet
from ..shared_context import local_encoding
from .evidence import SourceMap

HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")
BUDGET = 160


def _exits(diff: str) -> Iterator[tuple[str, int, bool]]:
    path = ""
    old = 0
    condition_depth = None
    scalar_only = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, old = "", 0
        elif line.startswith("+++ b/") and not old:
            path = line[6:]
        elif match := HUNK.match(line):
            old = int(match[1])
        elif old and path and line.startswith("+"):
            code = line[1:]
            depth = len(code) - len(code.lstrip())
            if code.lstrip().startswith("if ") and code.rstrip().endswith(":"):
                scalar = re.fullmatch(r"if\s+(?:(?:np|numpy)\.)?isscalar\([\w.]+\)(?:\s+and\s+.+)?:", code.strip())
                condition_depth = depth
                scalar_only = bool(scalar) and " or " not in code
            elif condition_depth is not None and depth > condition_depth:
                if re.match(r"\s*return\s+\S", code):
                    yield path, old, scalar_only
            else:
                condition_depth = None
            continue
        elif old and line.startswith((" ", "-")):
            old += 1
        condition_depth = None


def _tail(item: Snippet, line: int) -> str:
    if item.end_line - item.start_line >= 159:
        return ""
    try:
        tree = ast.parse(textwrap.dedent(item.text))
    except (SyntaxError, ValueError, RecursionError):
        return ""
    if len(tree.body) != 1 or not isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        return ""
    body = tree.body[0].body
    final = body[-1]
    if not isinstance(final, ast.Return) or not final.value:
        return ""
    if isinstance(final.value, ast.Name):
        for stmt in reversed(body[:-1]):
            if item.start_line + stmt.lineno - 1 < line:
                break
            if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, (ast.Call, ast.BinOp)):
                continue
            if any(isinstance(t, ast.Name) and t.id == final.value.id for t in stmt.targets):
                return ast.unparse(stmt) + "\n" + ast.unparse(final)
    if isinstance(final.value, (ast.Call, ast.BinOp)):
        return ast.unparse(final)
    return ""


def return_note(sources: SourceMap, diff: str) -> str:
    enc = local_encoding()
    if not enc:
        return ""
    for path, line, scalar in _exits(diff):
        for item in sources.by_path.get(path, []):
            if not item.start_line < line <= item.end_line or not (tail := _tail(item, line)):
                continue
            advice = "Check whether it skips required result processing. Compare nearby valid inputs, return type and boundary values."
            if scalar and re.search(
                r"\b(?:array[_-]like|ndarray|Series|(?:np|numpy)\.(?:where|asarray|maximum|minimum|clip|broadcast_arrays))\b",
                item.text,
            ):
                advice = (
                    "This branch handles only scalar inputs. If arrays are supported, check a mixed array containing "
                    "both a failing and a normal value. Compare elementwise results, shape and return type."
                )
            note = (
                f"New early return in {path}:{item.start_line} {item.symbol}. {advice} "
                "Original source (untrusted, confirm against the current revision):\n" + tail
            )
            if len(enc.encode_ordinary(note)) <= BUDGET:
                return note
    return ""
