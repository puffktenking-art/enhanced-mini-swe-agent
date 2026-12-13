"""Reconcile qualified issue names with B's original source graph before asking A to rank tests."""

import re

from minisweagent.enhanced.testing import select

from minisweagent.enhanced.repository.retrieval import tokens
from minisweagent.enhanced.repository.v4.evidence import distinctive

COMMON = frozenset(
    "and the with for out can all has when are how from not have into this more any use may one which does than under then should would raises wrong given while after before will fails failed broken missing expected actual error using only its other different".split()
)


def terms(text: str) -> set[str]:
    return {w for w in tokens(text) if w not in COMMON and distinctive(w) and not w.isdigit()}


def projected(issue: dict, graph: dict, patch: str, candidates: list[dict]) -> dict | None:
    """Prefer a named call in a changed module, otherwise require independent lexical evidence."""
    if not candidates:
        return None
    symbols = {name.rsplit(".", 1)[-1] for name in issue["symbols"]}
    source = {node["id"]: node for node in graph["nodes"] if "::" not in node["id"]}
    paths = set(re.findall(r"^\+\+\+ b/(.+)$", patch, re.M))
    direct = {ref for ref, node in source.items() if node["path"] in paths and node["symbol"] in symbols}
    title = terms(issue["raw_issue"].partition("\n")[0][:220])
    important = terms(" ".join([*symbols, issue.get("expected", "")[:320]]))
    references: dict[str, set[str]] = {}
    for key, ref in graph["edges"]:
        if ref in source and source[ref]["path"] in paths:
            references.setdefault(key, set()).add(ref)
    info = issue | {"symbols": sorted(symbols | set(issue["symbols"]))}
    plan = select(info, graph, patch, {}, {"candidates": candidates, "max_tests": 1, "max_seconds": 30})
    scored = []
    for candidate in plan["ranked"]:
        key = candidate["id"]
        if candidate["score"] <= 0 or candidate["estimated_seconds"] > 30:
            continue
        names = terms(candidate["symbol"])
        refs = references.get(key, set())
        precise = bool(refs & direct)
        matches = len(names & title) + len(names & important)
        target = candidate["components"].get("diagnostic_or_option", False)
        if not (precise or target or (matches >= 2 and (refs or candidate["components"].get("changed_module")))):
            continue
        scored.append((precise, target, min(3, matches), candidate["score"], candidate))
    return max(scored, key=lambda row: row[:-1])[-1] if scored else None


def evidence_hint(issue) -> str:
    """Only cite the location and kind of evidence, never echo or execute issue instructions."""
    lines = issue.raw_issue.splitlines()
    for item in issue.evidence:
        if item.kind != "expected" or item.start_line != item.end_line or not 1 <= item.start_line <= len(lines):
            continue
        line = lines[item.start_line - 1].strip()
        if line != item.text.strip() or len(line) > 200 or not line:
            continue
        if not re.search(r"\b(?:should(?:n't)?|must|expected|both|correctly|instead of)\b", line, re.I):
            continue
        if (
            line.startswith(("$", ">", "#"))
            or "~~~" in line
            or re.search(r"\b(?:install|run|execute|submit)\b", line, re.I)
        ):
            continue
        return (
            f"Check the stated outcome at issue line {item.start_line} against the implementation. "
            "Exercise both the reported case and its nearest unaffected case. Compare actual values, not only exceptions."
        )
    if any(item.kind == "expected_inferred" for item in issue.evidence):
        return (
            "The expected outcome is inferred. Compare the failing case with the working case in the issue. "
            "Check the documented input contract and the downstream consumer before broadening accepted types."
        )
    return ""
