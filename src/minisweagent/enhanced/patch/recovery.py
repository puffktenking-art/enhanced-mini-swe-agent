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


def verified_span(source: str, target: Snippet) -> str:
    lines = source.splitlines(keepends=True)
    if not 1 <= target.start_line <= target.end_line <= len(lines):
        raise PatchError("Invalid source line span")
    selected = "".join(lines[target.start_line - 1:target.end_line])
    if target.text.splitlines() != selected.splitlines():
        raise PatchError("The retrieved snippet differs from the pinned file")
    # The retriever can truncate a class or function at 160 lines while leaving a parsable prefix.
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            if (node.name == target.symbol.rsplit(".", 1)[-1] and target.start_line in (first, node.lineno)
                    and target.end_line == node.end_lineno):
                return selected
    raise PatchError("The retrieved span must cover one complete Python definition",
                     kind="incomplete_definition", path=target.path, symbols=(target.symbol,))


def rejected_target(context: RepoContext, error: PatchError) -> Snippet | None:
    """Only rewrite a whole definition when the rejected edit identifies it unambiguously."""
    if error.kind != "text_mismatch":
        return None
    matches = [s for s in context.snippets if s.path == error.path and s.symbol != "<module>"]
    if error.symbols:
        exact = [s for s in matches if s.symbol in error.symbols]
        matches = exact or [s for s in matches if any(
            name.endswith("." + s.symbol) or s.symbol.endswith("." + name) for name in error.symbols
        )]
    if len(matches) != 1:
        return None
    target = matches[0]
    # Use a local exact-text edit for large or potentially clipped definitions.
    if target.end_line - target.start_line + 1 >= 160 or len(target.text) > 4000:
        return None
    return target


def recovery_span(service: PatchService, context: RepoContext, target: Snippet | None) -> tuple[Snippet, str, str]:
    if context.revision != service.versions.current().revision:
        raise PatchError("The recovery context is stale")
    if target is not None and target not in context.snippets:
        raise PatchError("Select a retrieved Python definition")
    for hit in ([target] if target is not None else context.snippets):
        if not hit.path.endswith(".py") or hit.symbol == "<module>":
            continue
        try:
            source = service.versions.read(context.revision, hit.path)
            return hit, source, verified_span(source, hit)
        except PatchError:
            if target is not None:
                raise
    raise PatchError("No complete editable Python definition in the retrieved snippets", kind="incomplete_definition")


def repair_rejected(service: PatchService, issue: IssueContext, context: RepoContext, target: Snippet | None,
                    feedback: Diagnosis | TestResult, rejection: str, budget: Budget) -> PatchCandidate:
    if not rejection:
        raise PatchError("Supply the previous validation error")
    target, source, selected = recovery_span(service, context, target)
    start, lines = target.start_line - 1, source.splitlines(keepends=True)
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
            raise PatchError("Candidate makes no change", kind="no_change", path=target.path, symbols=(target.symbol,))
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
