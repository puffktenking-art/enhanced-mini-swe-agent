from dataclasses import asdict

from ..contracts import Diagnosis, PatchCandidate, RepoContext, TestResult
from ..events import EventLog
from .classifier import classify
from .log_parser import parse
from .root_cause import infer


def diagnose(test_result: TestResult, repo_context: RepoContext, diff: str, history: list[PatchCandidate],
             *, events: EventLog) -> Diagnosis:
    raw_ref = events.retain(test_result.raw_log(), ".log")
    events.record("test_observation", raw_log_ref=raw_ref, **{k: v for k, v in asdict(test_result).items()
                  if k not in {"stdout", "errors", "exception_info"}})
    parsed = parse(test_result)
    kind, state, regressed = classify(test_result, parsed)
    aligned = test_result.revision == repo_context.revision
    context = repo_context if aligned else RepoContext(test_result.revision, [])
    hyp, suggestion, query = infer(parsed, context, diff if aligned else "", kind, regressed)
    unknowns = []
    if not aligned:
        unknowns.append("Repository context and test revision differ. Refresh the index.")
    if state == "unknown":
        unknowns.append("Comparable before/after evidence is incomplete.")
    if hyp == "unknown" and kind != "Passed":
        unknowns.append("Root cause unconfirmed.")
    evidence = parsed.evidence
    if not evidence and parsed.raw.strip():
        evidence = [f"L{i}: {line[:380]}" for i, line in enumerate(parsed.raw.splitlines(), 1) if line.strip()][-4:]
    evidence = list(dict.fromkeys(evidence[:5] + evidence[-7:]))
    if test_result.returncode is not None:
        evidence.append(f"returncode={test_result.returncode}")
    evidence.extend(f"{node}: {test_result.before_status[node]} -> {test_result.statuses.get(node, 'FAILED')}" for node in regressed)
    if regressed:
        suggestion = "Preserve baseline behavior for " + ", ".join(regressed[:4]) + ". " + suggestion
    if diff and any(previous.diff == diff for previous in history):
        suggestion += " This diff already appears in the task history."
    result = Diagnosis("Regression" if regressed else kind, parsed.failed, parsed.locations, evidence,
                       hyp, suggestion, unknowns, kind, state, regressed, parsed.assertions,
                       test_result.revision, query, raw_ref)
    events.record("diagnosis", **asdict(result))
    return result
