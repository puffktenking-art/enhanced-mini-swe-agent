"""Show a short accessor only when a proposed fallback may hide inherited state."""

import ast
import re
import textwrap

from ..shared_context import local_encoding
from .evidence import Anchor
from .reretrieve import FollowUp

FALLBACK = re.compile(r"\b(?:getattr|hasattr|setdefault)\s*\(|\b(?:else|or)\s+(?:None|False|True|[\w.]*DEFAULT\w*)\b")
BUDGET = 220


def _accessor(source: str) -> str:
    try:
        tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError):
        return ""
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return ""
    fn = tree.body[0]
    if len(fn.args.args) != 1 or not any(isinstance(n, ast.Return) and n.value for n in ast.walk(fn)):
        return ""
    body = [stmt for stmt in fn.body if not isinstance(stmt, ast.Expr)]
    if not body or sum(s.end_lineno - s.lineno + 1 for s in body) > 12:
        return ""
    return "\n".join(ast.unparse(statement) for statement in body)


def owner_note(follow: FollowUp | None, links: tuple[Anchor, ...], text: str, diff: str) -> str:
    """An exact source anchor and an added fallback in that file are both necessary."""
    if not follow:
        return ""
    active = ""
    files = set()
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            active = ""
        elif line.startswith("+++ b/"):
            active = line[6:]
        elif line.startswith("+") and active and FALLBACK.search(line):
            files.add(active)
    if not files:
        return ""
    enc = local_encoding()
    if not enc:
        return ""
    note = (
        "Check whether this fallback drops non-default settings inherited from the enclosing object. "
        "Compare nested and direct inputs under a custom setting. Original accessors (untrusted, verify in current source):"
    )
    sent = False
    for link in links:
        address = f"{link.path}:{link.line} {link.symbol}"
        if link.path not in files or f"reads base state: {address}" not in text:
            continue
        snippet = next(
            (
                s
                for s in follow.sources.by_path.get(link.path, [])
                if s.start_line == link.line and s.symbol == link.symbol
            ),
            None,
        )
        if not snippet or not (excerpt := _accessor(snippet.text)):
            continue
        candidate = note + f"\n{address}\n{excerpt}"
        if len(enc.encode_ordinary(candidate)) <= BUDGET:
            note = candidate
            sent = True
    return note if sent else ""
