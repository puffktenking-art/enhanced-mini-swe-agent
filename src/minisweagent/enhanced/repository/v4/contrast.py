"""Locate contrasting public behavior in option lists and iterator consumers."""

import ast
import re
import textwrap

from .evidence import SourceMap

QUOTED = re.compile(r"""(['"`])([A-Za-z][A-Za-z0-9_.-]{1,23})\1""")


def _tree(text: str) -> ast.Module:
    try:
        return ast.parse(textwrap.dedent(text))
    except (SyntaxError, RecursionError, ValueError):
        return ast.Module(body=[], type_ignores=[])


def contrast_note(sources: SourceMap, lines: list[str]) -> str:
    """Use static membership checks only. An omission is a search lead, never a repair instruction."""
    for line in lines[:16]:
        options = {name for _, name in QUOTED.findall(line[:500])}
        if not 3 <= len(options) <= 6:
            continue
        for path, snippets in sorted(sources.by_path.items()):
            if not re.fullmatch(r"[\w./-]{1,120}\.py", path):
                continue
            for item in snippets:
                if sum(name in item.text for name in options) < len(options) - 1:
                    continue
                for node in ast.walk(_tree(item.text)):
                    if not isinstance(node, ast.Compare):
                        continue
                    for op, target in zip(node.ops, node.comparators, strict=True):
                        if not isinstance(op, (ast.In, ast.NotIn)) or not isinstance(
                            target, (ast.List, ast.Set, ast.Tuple)
                        ):
                            continue
                        if not all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in target.elts):
                            continue
                        values = {x.value for x in target.elts}
                        missing = options - values
                        if len(missing) != 1:
                            continue
                        number = item.start_line + target.lineno - 1
                        return (
                            f"Public source lead (untrusted): {path}:{number} compares against a collection containing "
                            f"{', '.join(sorted(options & values))} but omitting {next(iter(missing))}. Check if that distinction "
                            "is intentional. Trace the first change to the input before modifying downstream consumers."
                        )
    return ""


def iterator_note(sources: SourceMap, diff: str) -> str:
    """Find a local use of the same iterator that explicitly handles a domain failure."""
    for section in diff.split("\ndiff --git ")[:6]:
        path = re.search(r"^\+\+\+ b/([\w./-]{1,120}\.py)$", section, re.M)
        if not path:
            continue
        added = "\n".join(s[1:] for s in section.splitlines() if s.startswith("+") and not s.startswith("+++"))
        methods = set(re.findall(r"(?:\bfor \w+ in |\bnext\()\w+\.([a-z_]\w{2,})\(", added))
        if not methods:
            continue
        for item in sources.by_path.get(path[1], []):
            if not any(f".{name}(" in item.text for name in methods):
                continue
            tree = _tree(item.text)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Try) or len(node.body) != 1:
                    continue
                calls = [n for n in ast.walk(node.body[0]) if isinstance(n, ast.Call)]
                for call in calls:
                    if not isinstance(call.func, ast.Name) or call.func.id != "next" or not call.args:
                        continue
                    source = call.args[0]
                    if not isinstance(source, ast.Call) or not isinstance(source.func, ast.Attribute):
                        continue
                    if source.func.attr not in methods:
                        continue
                    for handler in node.handlers:
                        if not handler.type:
                            continue
                        for error in ast.walk(handler.type):
                            if isinstance(error, ast.Name) and error.id.endswith("Error") and error.id not in added:
                                line = item.start_line + node.lineno - 1
                                return (
                                    f"Local precedent (untrusted): {path[1]}:{line} handles {error.id} when consuming "
                                    f".{source.func.attr}(). Check how the new path behaves when iteration fails, "
                                    "including whether another candidate can still succeed."
                                )
    return ""
