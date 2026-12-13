"""C: reject inert edits and recover a uniquely identified function, never fuzzy-write."""
import ast
import textwrap

from ..retrieval import symbols


def validate(source, old, new):
    changed = source.replace(old, new, 1)
    try:
        before, after = ast.parse(source), ast.parse(changed)
        compile(after, "<candidate>", "exec")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid edit: {str(exc)[:160]}") from None
    if ast.dump(before) == ast.dump(after):
        raise ValueError("No semantic AST change")


def recover(source, old, new):
    """Only whitespace drift around a complete definition with an unchanged signature."""
    def definition(text):
        nodes = ast.parse(textwrap.dedent(text)).body
        if len(nodes) == 1 and isinstance(nodes[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
            return nodes[0]

    try:
        first, last = definition(old), definition(new)
        if (first is None or last is None or type(first) is not type(last) or first.name != last.name
                or ast.dump(first.args) != ast.dump(last.args) or first.decorator_list or last.decorator_list):
            return
        candidates = [n for _, n in symbols(ast.parse(source)) if n.name == first.name
                      and type(n) is type(first) and ast.dump(n) == ast.dump(first)]
    except (SyntaxError, ValueError, RecursionError):
        return
    if len(candidates) != 1:
        return
    target = candidates[0]
    lines = source.splitlines(keepends=True)
    exact = "".join(lines[target.lineno-1:target.end_lineno])
    if textwrap.dedent(exact).strip() != textwrap.dedent(old).strip() or source.count(exact) != 1:
        return
    indent = exact[:len(exact) - len(exact.lstrip())]
    return exact, textwrap.indent(textwrap.dedent(new).strip(), indent) + ("\n" if exact.endswith("\n") else "")
