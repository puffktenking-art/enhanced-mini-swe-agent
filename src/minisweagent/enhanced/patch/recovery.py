"""Recover a rejected candidate by replacing a verified symbol in the current revision."""

import ast
import json
import textwrap
from dataclasses import asdict

from ..adapters import Budget
from ..contracts import Diagnosis, IssueContext, PatchCandidate, PatchPlan, RepoContext, Snippet, TestResult
from .generator import PatchService, unified
from .planner import clipped
from .validator import PatchError


def definition(text: str):
    try:
        nodes = ast.parse(textwrap.dedent(text)).body
    except SyntaxError as exc:
        raise PatchError(f"Invalid replacement syntax: {exc}") from exc
    if len(nodes) != 1 or not isinstance(nodes[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        raise PatchError("Expected exactly one Python definition")
    node = nodes[0]
    return type(node).__name__, node.name, ast.dump(node.args) if hasattr(node, "args") else ""


def repair_rejected(service: PatchService, issue: IssueContext, context: RepoContext, target: Snippet,
                    feedback: Diagnosis | TestResult, rejection: str, budget: Budget) -> PatchCandidate:
    if target not in context.snippets or not target.path.endswith(".py") or not rejection:
        raise PatchError("Select a retrieved Python definition and supply the previous validation error")
    source = service.versions.read(context.revision, target.path)
    lines = source.splitlines(keepends=True)
    if not 1 <= target.start_line <= target.end_line <= len(lines):
        raise PatchError("Invalid source line span")
    start = target.start_line - 1
    selected = "".join(lines[start:target.end_line])
    if target.text.rstrip("\r\n") != selected.rstrip("\r\n"):
        raise PatchError("The retrieved snippet differs from the pinned file")
    identity = definition(selected)
    if isinstance(feedback, Diagnosis):
        evidence = {"observations": feedback.evidence, "hypothesis": feedback.hypothesis, "check": feedback.suggestion}
    else:
        evidence = {"raw_log": clipped(feedback.raw_log(), service.config.feedback_chars)}
    payload = {"issue": asdict(issue), "rejected_edit": rejection, "test_feedback": evidence, "path": target.path,
               "symbol": target.symbol, "current_definition": selected}
    instructions = ('Fix the current Python definition to satisfy the issue and preserve other inputs. '
                    'Return exactly one JSON object with "replacement" (the entire corrected function or class, '
                    'including its original declaration and indentation) and "reason" (one sentence). '
                    'Give Python source, not Markdown. If a tool is required put the JSON in its command field.')
    try:
        reply = service.model.complete([{"role": "system", "content": instructions},
                                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                                       budget, "repair_rejected")
        replacement, reason = reply.get("replacement"), reply.get("reason")
        if not isinstance(replacement, str) or not isinstance(reason, str) or not reason.strip():
            raise PatchError("Expected replacement source and a reason")
        if definition(replacement) != identity:
            raise PatchError("The replacement changed the selected definition or its signature")
        indent = selected[:len(selected) - len(selected.lstrip(" \t"))]
        newline = "\r\n" if "\r\n" in selected else "\n"
        block = textwrap.indent(textwrap.dedent(replacement).strip("\r\n"), indent)
        block = newline.join(block.splitlines()) + (newline if selected.endswith("\n") else "")
        updated = "".join(lines[:start] + [block] + lines[target.end_line:])
        diff = unified(target.path, source, updated)
        if not diff:
            raise PatchError("Candidate makes no change")
        plan = PatchPlan([target.symbol], [f"Replace {target.path}:{target.start_line}-{target.end_line} at the pinned revision."],
                         issue.expected or issue.raw_issue, "Check the visible baseline cases for this definition.")
        candidate = PatchCandidate.create(context.revision, diff, reason=reason, symbols=[target.symbol], plan=plan)
        service.versions.validate(candidate)
    except Exception as exc:
        service.events.record("recovery_error", revision=context.revision, error=str(exc), kind=type(exc).__name__)
        raise
    service.events.record("recovered_proposal", candidate_id=candidate.candidate_id, revision=context.revision,
                          rejected_reason=rejection, reason=reason, diff_ref=service.events.retain(diff, ".patch"))
    return candidate
