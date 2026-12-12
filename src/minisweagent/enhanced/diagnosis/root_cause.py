import json
import re
from dataclasses import asdict

from ..contracts import Diagnosis, RepoContext, Snippet
from .log_parser import ParsedLog


def changed_regions(diff: str) -> list[tuple[str, int, int]]:
    """New-side edited lines only. A deletion points at the surviving line at the edit boundary."""
    regions = []
    path, pos, old_left, new_left = "", 0, 0, 0
    for line in diff.splitlines():
        if old_left or new_left:
            if line.startswith("\\"):
                continue
            if line.startswith(("-", "+")) and path and path != "/dev/null":
                spot = max(1, pos)
                if regions and regions[-1][0] == path and regions[-1][2] + 1 >= spot >= regions[-1][1]:
                    regions[-1] = (path, regions[-1][1], max(spot, regions[-1][2]))
                else:
                    regions.append((path, spot, spot))
            if line.startswith((" ", "-")):
                old_left -= 1
            if line.startswith((" ", "+")):
                new_left -= 1
                pos += 1
        elif line.startswith("+++ "):
            path = line[4:].split("\t")[0].removeprefix("b/")
        elif hunk := re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line):
            old_left, pos, new_left = int(hunk[1] or 1), int(hunk[2]), int(hunk[3] or 1)
    return regions


def links(snippet: Snippet, path: str, start: int, end: int) -> bool:
    return (path == snippet.path or path.endswith("/" + snippet.path)) and start <= snippet.end_line and end >= snippet.start_line


def infer(parsed: ParsedLog, context: RepoContext, diff: str, kind: str, regressed: list[str]) -> tuple[str, str, dict]:
    regions = changed_regions(diff)
    ranked = []
    for snippet in context.snippets:
        frames = [loc for loc in parsed.locations if links(snippet, loc.path, loc.line, loc.line)]
        hits = [start for path, start, end in regions if links(snippet, path, start, end)]
        if frames or hits:
            line = frames[-1].line if frames else max(snippet.start_line, hits[0])
            ranked.append((2 * bool(frames) + bool(hits), snippet, line, "stack" if frames else "candidate hunk"))
    ranked.sort(key=lambda item: -item[0])
    symbols = list(dict.fromkeys(s.symbol for _, s, _, _ in ranked if s.symbol))
    query = {"paths": list(dict.fromkeys([x.path for x in reversed(parsed.locations)] + [s.path for _, s, _, _ in ranked])),
             "symbols": symbols, "failed_tests": parsed.failed,
             "neighbors": list(dict.fromkeys(n for s in symbols for n in context.neighbors.get(s, []))),
             "graph_ref": context.graph_ref}
    if kind in {"EnvironmentError", "Timeout"}:
        return "unknown", "Check the runner and repeat the same test before changing code.", query
    if kind == "Passed":
        return "unknown", "Use the common regression suite to verify this candidate.", query
    if ranked and ranked[0][3] == "stack":
        _, snippet, line, source = ranked[0]
        observation = parsed.assertions[-1][:180] if parsed.assertions else kind
        return (f"{snippet.path}:{line} ({snippet.symbol}, {source}) may explain {observation}.",
                "Inspect this symbol and its callers against the failing assertion, then rerun the same test.", query)
    if parsed.locations:
        frame = parsed.locations[-1]
        return "unknown", f"Inspect the observed frame at {frame.path}:{frame.line} and rerun the failing check.", query
    return "unknown", "Compare the reproduction's actual and expected behavior, then rerun the same check.", query


def model_inference(diag: Diagnosis, context: RepoContext, diff: str, model, budget) -> bool:
    """Only accept a model inference when its citation is present in the indexed snippet or observed stack."""
    messages = [{"role": "system", "content": 'Return a JSON object with "hypothesis", "suggestion", "path" and '
                 '"line" (integer). Cite the observed stack or supplied source. If uncertain, use hypothesis "unknown". '
                 'For a tool-based model, put the JSON in its command field.'},
                {"role": "user", "content": json.dumps({"evidence": diag.evidence, "regressions": diag.regressed_tests,
                 "snippets": [asdict(s) for s in context.snippets], "neighbors": diag.query_spec["neighbors"],
                 "diff": diff[:8000]}, ensure_ascii=False)}]
    data = model.complete(messages, budget, "diagnosis")
    hypothesis, suggestion = data.get("hypothesis"), data.get("suggestion")
    path, line = data.get("path"), data.get("line")
    if not all(isinstance(x, str) and x.strip() for x in (hypothesis, suggestion, path)) or type(line) is not int:
        return False
    cited = any(s.path == path and s.start_line <= line <= s.end_line for s in context.snippets)
    cited |= any(loc.path == path and loc.line == line for loc in diag.locations)
    if not cited or hypothesis.strip().lower() == "unknown":
        return False
    diag.hypothesis = f"{path}:{line} (model hypothesis): {hypothesis}"
    diag.suggestion = suggestion
    return True
