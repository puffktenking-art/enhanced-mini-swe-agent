"""Presentation-only repair context. Never changes retrieval candidates or scores."""

import ast
import hashlib
import re
from dataclasses import asdict
from pathlib import Path

from jinja2 import StrictUndefined, Template

from .retrieval import RepoContext, imported_module

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _header_end(node):
    first = node.body[0]
    first_start = min([first.lineno, *[d.lineno for d in getattr(first, "decorator_list", [])]])
    return max(node.lineno, first_start - 1)


def _local_path(root: Path, value: str, execution_root: str = "/testbed") -> str | None:
    value = value.replace("\\", "/")
    prefix = execution_root.replace("\\", "/").rstrip("/") + "/"
    if value.startswith(prefix) or (":" in prefix and value.casefold().startswith(prefix.casefold())):
        value = value[len(prefix):]
    path = (root / value).resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else None


def _definitions(tree):
    result = {}
    for node in tree.body:
        if isinstance(node, DEFINITIONS):
            result[(node.name, node.lineno)] = (node, None)
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        result[(f"{node.name}.{method.name}", method.lineno)] = (method, node)
    return result


def build_c_context(context: RepoContext, root: Path, *, visible_failure: str = "",
                    function_lines: int = 400, window_radius: int = 20,
                    execution_root: str = "/testbed") -> dict:
    """Keep every original excerpt; enrich boundaries and provide current failure windows."""
    root = root.resolve()
    sources, requests, trees, definitions, source_errors = {}, [], {}, {}, {}

    def load(path):
        if path in sources:
            return sources[path]
        local = _local_path(root, path)
        if local is None or not (root / local).is_file():
            return None
        lines = (root / local).read_text(encoding="utf-8").splitlines()
        sources[path] = lines
        try:
            trees[path] = ast.parse("\n".join(lines), filename=path)
            definitions[path] = _definitions(trees[path])
        except SyntaxError as error:
            source_errors[path] = {"message": error.msg, "line": error.lineno}
        return lines

    def request(path, start, end, *, retrieved=None):
        lines = load(path)
        current = "\n".join(lines[start - 1:end]) if lines is not None and 1 <= start <= end <= len(lines) else None
        text = current if retrieved is None else retrieved
        if text is None:
            return None
        if len(text.split("\n")) != end - start + 1:
            return {"path": path, "start_line": start, "end_line": end, "inline_text": text,
                    "snapshot": "retrieved_only", "note": "Stored excerpt has nonmatching line bounds."}
        snapshot = "current" if current == text else "retrieved_only"
        ref = {"path": path, "start_line": start, "end_line": end, "snapshot": snapshot}
        requests.append((ref, text))
        return ref

    candidates = []
    for rank, hit in enumerate(context.hits, 1):
        item = {k: v for k, v in asdict(hit).items() if k != "snippet"}
        item.update(rank=rank, retrieved_code=request(hit.path, hit.start_line, hit.end_line, retrieved=hit.snippet))
        lines = load(hit.path)
        node, owner = definitions.get(hit.path, {}).get((hit.symbol, hit.start_line), (None, None))
        if item["retrieved_code"]["snapshot"] != "current":
            node = None
        if node is not None:
            start = min([node.lineno, *[d.lineno for d in node.decorator_list]])
            end = node.end_lineno
            is_class = isinstance(node, ast.ClassDef)
            shown_end = hit.end_line if is_class else max(hit.end_line, min(end, start + function_lines - 1))
            item["definition"] = {"kind": "class_excerpt" if is_class else "function",
                                  "start_line": start, "end_line": end, "complete": shown_end >= end,
                                  "decorators": [ast.unparse(d) for d in node.decorator_list],
                                  "shown_code": request(hit.path, start, shown_end),
                                  "not_shown": [[shown_end + 1, end]] if shown_end < end else []}
            if owner is not None:
                owner_start = min([owner.lineno, *[d.lineno for d in owner.decorator_list]])
                item["owner"] = {"symbol": owner.name, "bases": [ast.unparse(b) for b in owner.bases],
                                 "header_code": request(hit.path, owner_start, _header_end(owner))}
        else:
            item["definition"] = {"kind": "module_excerpt" if hit.symbol == "<module>" else "unmatched_excerpt",
                                  "complete": False, "file_lines": len(lines) if lines is not None else None,
                                  "note": "Only the referenced range is shown; inspect current file before editing."}
        candidates.append(item)

    imports, direct_calls, dependencies, retained_edges = [], [], [], set()
    for item in candidates:
        path = item["path"]
        tree = trees.get(path)
        definition = item["definition"]
        if tree is None or item["retrieved_code"]["snapshot"] != "current":
            continue
        code = definition.get("shown_code", item["retrieved_code"])
        start, end = code["start_line"], code["end_line"]
        nodes = [n for n in ast.walk(tree) if start <= getattr(n, "lineno", 0) <= end]
        names = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        aliases = {}
        for statement in tree.body:
            if isinstance(statement, ast.Import):
                mapping = {a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0]
                           for a in statement.names}
            elif isinstance(statement, ast.ImportFrom):
                module = imported_module(root / path, statement.module, statement.level, root).removeprefix("src.")
                mapping = {a.asname or a.name: f"{module}.{a.name}" for a in statement.names}
            else:
                continue
            used = sorted(names & mapping.keys())
            if used:
                imports.append({"rank": item["rank"], "path": path, "used_names": used,
                                "code": request(path, statement.lineno, statement.end_lineno)})
                aliases.update({name: mapping[name] for name in used})
                for edge_source, target in context.relations:
                    if edge_source != path:
                        continue
                    target_module = target.removeprefix("src/").removesuffix("/__init__.py").removesuffix(".py").replace("/", ".")
                    if any(value.startswith(target_module + ".") or value == target_module for value in aliases.values()):
                        retained_edges.add((path, target))
        local_defs = {n.name: n for n in tree.body if isinstance(n, DEFINITIONS)}
        owner = item.get("owner", {}).get("symbol")
        if definition["kind"] == "class_excerpt":
            owner = item["symbol"]
        owner_node = local_defs.get(owner)
        methods = {n.name for n in owner_node.body if isinstance(n, DEFINITIONS)} if owner_node else set()
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            target, resolution = None, None
            if isinstance(func, ast.Name):
                if func.id in aliases:
                    target, resolution = aliases[func.id], "import_alias"
                elif func.id in local_defs:
                    target, resolution = f"{path}:{func.id}", "local_definition"
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if func.value.id in aliases:
                    target, resolution = f"{aliases[func.value.id]}.{func.attr}", "import_alias"
                elif func.value.id in {"self", "cls"} and func.attr in methods:
                    target, resolution = f"{path}:{owner}.{func.attr}", "same_class_static"
            if target:
                direct_calls.append({"rank": item["rank"], "line": node.lineno,
                                     "source": f"{path}:{item['symbol']}", "target": target,
                                     "resolution": resolution})
        attribute_names = {n.attr for n in nodes if isinstance(n, ast.Attribute) and
                           isinstance(n.value, ast.Name) and n.value.id in {"self", "cls"}
                           and isinstance(n.ctx, ast.Load)}
        declarations = [(statement, names) for statement in tree.body]
        if owner_node:
            declarations += [(statement, attribute_names) for statement in owner_node.body]
        for statement, referenced in declarations:
            assigned = set()
            if isinstance(statement, ast.Assign):
                assigned = {n.id for target in statement.targets for n in ast.walk(target) if isinstance(n, ast.Name)}
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                assigned = {statement.target.id}
            if assigned & referenced:
                dependencies.append({"rank": item["rank"], "names": sorted(assigned & referenced),
                                     "code": request(path, statement.lineno, statement.end_lineno)})
            elif isinstance(statement, DEFINITIONS) and statement.name in referenced:
                header_start = min([statement.lineno, *[d.lineno for d in statement.decorator_list]])
                header_end = _header_end(statement)
                dependencies.append({"rank": item["rank"], "names": [statement.name], "complete": False,
                                     "note": "Declaration only; read its body if needed.",
                                     "code": request(path, header_start, max(header_start, header_end))})

    locations = re.findall(r'File ["\']([^"\']+\.py)["\'], line (\d+)', visible_failure)
    locations += re.findall(r"([\w./\\-]+\.py):(\d+)", visible_failure)
    windows, seen_locations = [], set()
    for raw_path, reported_line in reversed(locations):
        path = _local_path(root, raw_path, execution_root)
        if path is None or (path, reported_line) in seen_locations:
            continue
        seen_locations.add((path, reported_line))
        lines = load(path)
        if not lines:
            windows.append({"path": path, "reported_line": int(reported_line), "status": "missing_or_empty"})
            continue
        line = max(1, min(int(reported_line), len(lines)))
        start, end = max(1, line - window_radius), min(len(lines), line + window_radius)
        windows.append({"path": path, "reported_line": int(reported_line),
                        "reported_line_in_range": int(reported_line) == line,
                        "parse_status": "syntax_error" if path in source_errors else "parsed",
                        "parse_error": source_errors.get(path), "code": request(path, start, end)})

    # Exact duplicate source coordinates share one block. Conflicting snapshots remain separate.
    merged = {}
    for ref, text in requests:
        key = (ref["path"], ref["snapshot"])
        lines = text.split("\n")
        if len(lines) != ref["end_line"] - ref["start_line"] + 1:
            key += (hashlib.sha256(text.encode()).hexdigest(),)
        values = merged.setdefault(key, {})
        if any(n in values and values[n] != value for n, value in enumerate(lines, ref["start_line"])):
            key += (hashlib.sha256(text.encode()).hexdigest(),)
            values = merged.setdefault(key, {})
        values.update(enumerate(lines, ref["start_line"]))
        ref["_group"] = key
    blocks, groups = [], {}
    for key, lines in merged.items():
        ranges = []
        for line in sorted(lines):
            if not ranges or line != ranges[-1][-1] + 1:
                ranges.append([])
            ranges[-1].append(line)
        for group in ranges:
            block = {"id": f"source_{len(blocks) + 1}", "path": key[0], "snapshot": key[1],
                     "start_line": group[0], "end_line": group[-1],
                     "text": "\n".join(lines[n] for n in group)}
            blocks.append(block)
            groups.setdefault(key, []).append(block)
    for ref, _text in requests:
        options = groups[ref.pop("_group")]
        block = next(b for b in options if b["start_line"] <= ref["start_line"] and b["end_line"] >= ref["end_line"])
        ref["block_id"] = block["id"]
    return {"schema": "c_context_v1", "revision": context.revision,
            "instructions": "Candidates retain V1 rank and scores. Code refs use source_blocks ids and inclusive "
            "absolute file line numbers. Only complete=true definitions are complete. Static links are not runtime "
            "proof. Failure windows are supplemental current source, not additional ranked candidates. "
            "Read current files before editing. Full retrieval metadata is archived outside this prompt.",
            "ranked_candidates": candidates, "source_blocks": blocks, "imports": imports,
            "direct_calls": direct_calls, "dependencies": dependencies, "relations": sorted(retained_edges),
            "failure_windows": windows, "parse_errors": context.parse_errors,
            "archive_counts": {"original_calls": len(context.calls), "original_relations": len(context.relations),
                               "unresolved_original_calls": sum(t.startswith("unknown:") for _, t in context.calls)}}


def render_c_context(payload: dict) -> str:
    """Readable prompt; detailed machine metadata remains in the saved payload."""
    def ref_text(ref):
        if not ref:
            return "not available"
        if "inline_text" in ref:
            return "inline retrieved excerpt: " + ref["inline_text"]
        return f"{ref['block_id']}:{ref['start_line']}-{ref['end_line']} ({ref['snapshot']})"

    dependencies = {}
    for category in ("imports", "dependencies"):
        for item in payload[category]:
            ref = item["code"]
            if not ref:
                continue
            key = (category, ref_text(ref))
            row = dependencies.setdefault(key, {"category": category, "reference": ref_text(ref),
                                                "ranks": set(), "names": set()})
            row["ranks"].add(item["rank"])
            row["names"].update(item.get("used_names", item.get("names", [])))
    links = {}
    for call in payload["direct_calls"]:
        key = (call["source"], call["line"], call["target"], call["resolution"])
        links.setdefault(key, set()).add(call["rank"])
    fence = "`" * max(3, max((len(m) + 1 for b in payload["source_blocks"] for m in re.findall(r"`+", b["text"])), default=3))
    template = Template('''C_CONTEXT_V1 — retrieval revision {{ p.revision }}
{{ p.instructions }}

Ranked candidates (original order):
{% for h in p.ranked_candidates %}#{{ h.rank }} {{ h.path }} :: {{ h.symbol }} | score={{ h.score }} | {{ h.reason }}
Original excerpt: {{ ref(h.retrieved_code) }}
{% if h.definition.shown_code is defined %}Definition {{ h.definition.kind }} {{ h.definition.start_line }}-{{ h.definition.end_line }}; complete={{ h.definition.complete }}; shown={{ ref(h.definition.shown_code) }}; not_shown={{ h.definition.not_shown }}
{% else %}{{ h.definition.kind }}; complete=false. {{ h.definition.note }}
{% endif %}{% if h.owner is defined %}Owner {{ h.owner.symbol }}; bases={{ h.owner.bases }}; header={{ ref(h.owner.header_code) }}
{% endif %}{% endfor %}
Direct supporting declarations (dependency headers are not full implementations):
{% for d in declarations %}{{ d.category }} for ranks {{ d.ranks|sort }}: {{ d.names|sort }} => {{ d.reference }}
{% endfor %}
Statically associated direct calls (not runtime proof):
{% for key, ranks in links.items() %}Ranks {{ ranks|sort }}, {{ key[0].split(':')[-1] }}:{{ key[1] }} -> {{ key[2] }} [{{ key[3] }}]
{% endfor %}Direct import edges: {{ p.relations }}

Visible failure windows (supplemental, not ranked):
{% for w in p.failure_windows %}{{ w.path }} reported line {{ w.reported_line }}; {{ w.parse_status|default(w.status|default('unknown')) }}; {{ w.parse_error|default('') }}; code={{ ref(w.code|default(none)) }}
{% endfor %}
Source blocks (absolute file line numbers):
{% for b in p.source_blocks %}{{ b.id }} {{ b.path }}:{{ b.start_line }}-{{ b.end_line }} [{{ b.snapshot }}]
{{ fence }}python
{{ b.text }}
{{ fence }}
{% endfor %}Full original retrieval graph and diagnostic metadata are archived. Omitted uncertain calls are not asserted as dependencies.
''', undefined=StrictUndefined, trim_blocks=True)
    return template.render(p=payload, ref=ref_text, declarations=list(dependencies.values()), links=links, fence=fence)
