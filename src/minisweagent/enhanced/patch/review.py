"""Short review questions tied to the first production edit, without a second model call."""
import builtins
import re
import symtable
from collections.abc import Callable

from .validator import PatchError


def _dangling_names(source: str, removed: set[str]) -> list[str]:
    table = symtable.symtable(source, "<candidate>", "exec")
    pending = [table]
    referenced = set()
    while pending:
        scope = pending.pop()
        pending.extend(scope.get_children())
        for name in removed.intersection(scope.get_identifiers()):
            symbol = scope.lookup(name)
            if symbol.is_global() and symbol.is_referenced():
                referenced.add(name)
    defined = {s.get_name() for s in table.get_symbols() if s.is_assigned() or s.is_imported()}
    return sorted(referenced - defined - set(dir(builtins)))


def change_review(diff: str, read: Callable[[str], str]) -> tuple[str, str]:
    """Surface a risk, not a correctness verdict. Only inspect validated snapshot files."""
    deleted: dict[str, set[str]] = {}
    additions = []
    path = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].removeprefix("b/").split("\t")[0]
        elif path.endswith(".py"):
            match = re.match(r"^-(?:(?:async )?def |class )([a-zA-Z_]\w*)\s*[:(]", line)
            match = match or re.match(r"^-([a-zA-Z_]\w*)\s*(?:=(?!=)|:)", line)
            if match:
                deleted.setdefault(path, set()).add(match[1])
            elif line.startswith("+") and not line[1:].lstrip().startswith("#"):
                additions.append(line[1:].strip())
    for path, names in list(deleted.items())[:2]:
        try:
            dangling = _dangling_names(read(path), names)
        except (PatchError, SyntaxError, ValueError, RecursionError):
            continue
        if dangling:
            names_str = ", ".join(dangling[:3])[:100]
            return "binding", (f"Check removed global names still referenced in {path[:95]}: {names_str}. "
                               "Exercise the callers that use them, including optional paths.")
    if any(line.startswith(("except ", "except:", "raise ")) for line in additions):
        return "exception", ("Check the exception boundary. Which inputs should still raise? "
                             "Compare related paths and the caller's expected return value or error.")
    if any(line.startswith(("def ", "async def ", "class ")) for line in additions):
        return "interface", ("Compare the new API with an existing peer. Does it implement the full behavior "
                             "requested by the issue, or only the operation in the example?")
    if any(line.startswith(("if ", "elif ", "return ", "assert ")) for line in additions):
        return "branch", ("Trace both sides of the changed branch through a real caller. "
                          "Check the full result and confirm the fix preserves a neighboring case.")
    return "contract", ("Re-read the issue title and expected behavior. Test a different input or caller that "
                        "would expose a fix specific to the example. Check the exact output and side effects.")
