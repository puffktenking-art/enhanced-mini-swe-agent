"""Rank public control tests against the production code changed by the current patch."""
import ast
import re
from pathlib import PurePosixPath

from ..patch.diagnosis import changed_regions
from ..retrieval import symbols, words
from ..workspace import is_test


COMMON = frozenset("test tests self cls func none true false value values result args kwargs return "
                   "getattr hasattr setattr isinstance opts format option options default append super".split())


def tokens(text):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text) + " " + text
    return set(words(text)) - COMMON


def option_keys(scopes, edited):
    """Resolve option keys used by changed getattr calls, including local string constants."""
    constants = {}
    for scope in scopes:
        for stmt in scope.body:
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = stmt.value.value
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.value, ast.Constant):
                if isinstance(stmt.target, ast.Name):
                    constants[stmt.target.id] = stmt.value.value
    keys = set()
    for call in edited:
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or call.func.id != "getattr" or len(call.args) < 2):
            continue
        arg = call.args[1]
        if isinstance(arg, ast.Constant):
            name = arg.value
        elif isinstance(arg, ast.Name):
            name = constants.get(arg.id)
        elif isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) and arg.value.id in {"self", "cls"}:
            name = constants.get(arg.attr)
        else:
            continue
        if isinstance(name, str) and name not in COMMON and re.fullmatch(r"[A-Za-z_][\w]{2,39}", name):
            keys.add(name.lower())
    return keys


def affected(files, patch, *, original=False):
    """Use the nearest edited function, with the conditions of enclosing branches."""
    ranges = {}
    for path, start, end in changed_regions(patch, original=original):
        if path.endswith(".py") and not is_test(path) and path in files:
            ranges.setdefault(path, []).append((start, end))
    risks = []
    for path, segments in ranges.items():
        parsed = ast.parse(files[path])
        declared = dict(symbols(parsed))
        for name, fn in declared.items():
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local = [(start, end) for start, end in segments if fn.lineno <= end and start <= fn.end_lineno]
            if not local:
                continue

            def touched(node):
                return hasattr(node, "lineno") and any(
                    node.lineno <= end and start <= node.end_lineno for start, end in local
                )

            edited = [node for node in ast.walk(fn) if touched(node)]
            signals = set()
            for node in edited:
                if isinstance(node, ast.If):
                    signals.update(tokens(ast.unparse(node.test)))
                elif isinstance(node, ast.Attribute):
                    signals.update(tokens(node.attr))
                elif isinstance(node, ast.Name):
                    signals.update(tokens(node.id))
            owners = name.split(".")[:-1]
            scope = declared.get(".".join(owners))
            keys = option_keys([parsed, scope] if scope else [parsed], edited)
            risks.append({"path": path, "symbol": name, "api": fn.name, "owner": tokens(" ".join(owners)),
                          "signals": signals, "options": keys})
    return risks


def public_catalog(index):
    return tuple(entry for entry in index.entries
                 if is_test(entry[0]["path"]) and entry[0]["symbol"].count(".") <= 1
                 and entry[0]["symbol"].split(".")[-1].startswith("test_"))


def choose_control(files, patch, issue, catalog, base_results=None, *, original_files=None):
    targets = {(r["path"], r["symbol"]): r for r in affected(files, patch)}
    if original_files is not None:
        for risk in affected(original_files, patch, original=True):
            entry = targets.setdefault((risk["path"], risk["symbol"]), risk)
            entry["signals"].update(risk["signals"])
            entry["options"].update(risk["options"])
    risks = list(targets.values())
    if not risks:
        return None
    base_results = base_results or {}
    title = tokens(issue.split("\n", 1)[0])
    ranked = []
    for risk in risks:
        module = PurePosixPath(risk["path"]).stem
        api = risk["api"].lstrip("_")
        for info, bag, _length, calls in catalog:
            path, symbol = info["path"], info["symbol"]
            if not re.fullmatch(r"[\w./-]+\.py", path) or ".." in path or path.startswith(("-", "/", ".")):
                continue
            node = "::".join((path, *symbol.split(".")))
            if base_results.get(node) in {"fail", "unknown"}:
                continue
            test_name = tokens(symbol)
            covered = risk["signals"] & bag.keys()
            options = risk["options"] & bag.keys()
            direct = risk["api"] in calls or api in test_name
            owner = risk["owner"] & bag.keys()
            nearby = PurePosixPath(path).stem.removeprefix("test_").removeprefix("unittest_") == module
            actionable = bool(options or direct or (owner and covered) or (nearby and covered))
            if not actionable:
                continue
            score = (bool(options), bool(direct and (owner or nearby or covered)), bool(direct), bool(owner and covered),
                     len(covered & test_name), len(risk["owner"] & test_name), len(title & test_name),
                     len(covered), base_results.get(node) == "pass", nearby)
            ranked.append((score, node, risk, options))

    if ranked:
        _, node, risk, options = min(ranked, key=lambda row: (tuple(-v for v in row[0]), row[1]))
    else:
        node, risk, options = None, risks[0], set()
    hint = {"target": f"{risk['path']}::{risk['symbol']}"}
    if node:
        hint["test"] = node
    if options or risk["options"]:
        keys = ", ".join(sorted(options or risk["options"])[:2])
        hint["case"] = f"Preserve a non-default {keys} on the affected path. If the public test covers a different path, adapt its input setting in the issue probe."
    else:
        hint["case"] = ("Use the existing control slot to exercise the changed operation on a nearby input "
                        "whose original behavior should stay the same. Prefer a case that reaches the changed branch.")
    return hint
