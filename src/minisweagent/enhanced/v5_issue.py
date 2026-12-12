"""Append a short, traceable digest of explicit public requirements."""

import re

from minisweagent.enhanced.issue.models import IssueEvidence
from minisweagent.enhanced.issue.parser import parse

_HEADING = "Public issue evidence (line numbers refer to the original issue):"
_EXPLICIT = re.compile(
    r"\b(?:expected|should|must|preserve|keep|works?|both|only|already|without)\b", re.I
)
_SPECULATIVE = re.compile(
    r"\b(?:not (?:really )?sure|it seems|unsure|perhaps|maybe|likely|i think|i suspect|might be nice|my thought)\b", re.I
)
_OUTPUT_LEAD = re.compile(
    r"\b(?:expec(?:t|et)ed (?:output|result|message)|(?:should|must) (?:flag|print|return|produce|look like))\b", re.I
)


def _line_label(start: int, end: int) -> str:
    return f"L{start}" if start == end else f"L{start}–L{end}"


def augment_issue(raw_issue: str) -> str:
    if _HEADING in raw_issue.splitlines():
        return raw_issue
    issue = parse(raw_issue)
    evidence = list(issue.evidence)
    raw_lines = raw_issue.splitlines()
    code_lines = {number for block in issue.code_blocks for number in range(block.start_line, block.end_line + 1)}
    comment = False
    for number, line in enumerate(raw_lines, 1):
        if number in code_lines:
            continue
        if comment or "<!--" in line:
            comment = "-->" not in line
            continue
        if _EXPLICIT.search(line) and re.search(r"\b(?:when|if|both|only|already|without|instead)\b", line, re.I):
            evidence.append(IssueEvidence(kind="condition", text=line, start_line=number, end_line=number))
    for block in issue.code_blocks:
        lead = next((line.strip() for line in reversed(raw_lines[:block.start_line - 2]) if line.strip()), "")
        if _OUTPUT_LEAD.search(lead) and not _SPECULATIVE.search(lead):
            evidence.append(
                IssueEvidence(kind="expected", text=block.code, start_line=block.start_line, end_line=block.end_line)
            )
    order = {"expected": 0, "constraint": 1, "condition": 2, "expected_inferred": 2, "actual": 3}
    candidates = sorted(
        (item for item in evidence if item.kind in order),
        key=lambda item: (
            order[item.kind],
            item.kind == "expected" and item.start_line not in code_lines,
            item.start_line,
        ),
    )
    seen: set[tuple[int, int]] = set()
    notes: list[str] = []
    quotes: set[str] = set()
    counts: dict[str, int] = {}
    diagnostic = next(
        (
            item for item in evidence if item.kind == "traceback"
            and re.match(r"^\s*(?:[\w.]+)?(?:Error|Exception):", item.text)
        ),
        None,
    )
    reminder = (
        f"- {_line_label(diagnostic.start_line, diagnostic.end_line)} (exception): "
        "Check nearby exception branches in the source for the returned type, value, or sentinel. "
        "Infer a result only from the documented contract or existing behavior."
        if diagnostic else ""
    )
    remaining = 150 - len(_HEADING.split()) - len(reminder.split())
    for item in candidates:
        lines = (item.start_line, item.end_line)
        quote = item.text.strip("\n")
        kind = "condition" if item.kind == "expected_inferred" else item.kind
        if lines in seen or quote.strip() in quotes or not quote.strip() or counts.get(kind, 0) >= 4:
            continue
        if item.start_line not in code_lines and (
            _SPECULATIVE.search(quote)
            or quote.strip().endswith(("?", ":")) and kind != "condition"
            or re.match(r"^\s*(?:or|and) this", quote, re.I)
        ):
            continue
        note = f"- {_line_label(*lines)} ({kind}):\n" + "\n".join(
            "> " + line for line in quote.splitlines()
        )
        size = len(note.split())
        if size > remaining or size > 68:
            continue
        seen.add(lines)
        notes.append(note)
        quotes.add(quote.strip())
        counts[kind] = counts.get(kind, 0) + 1
        remaining -= size
    if reminder:
        notes.append(reminder)
    return raw_issue + "\n\n" + _HEADING + "\n" + "\n".join(notes) if notes else raw_issue
