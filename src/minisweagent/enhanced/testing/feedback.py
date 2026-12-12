from minisweagent.enhanced.testing.core import compare


def _excerpt(text: str, limit: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def summarize_feedback(
    before: dict, after: dict, *, issue_reproduction: dict | None = None, reported_error: str | None = None
) -> dict:
    """Summarize paired visible evidence for one candidate, without reading test logs."""
    comparison = compare(before, after)
    before_tests = before.get("tests", {})
    after_tests = after.get("tests", {})
    transitions = ("pass_to_fail", "fail_to_fail", "missing_after", "inconclusive", "missing_before", "fail_to_pass")
    priority = [(transition, test_id) for transition in transitions for test_id in comparison[transition]]
    details = []
    for transition, test_id in priority[:3]:
        base = before_tests.get(test_id, {})
        candidate = after_tests.get(test_id, {})
        row = {
            "test": _excerpt(test_id, 160),
            "transition": transition,
            "before": base.get("status", "missing"),
            "after": candidate.get("status", "missing"),
        }
        diagnostic = candidate.get("diagnostic") or candidate.get("error")
        if diagnostic:
            row["candidate_diagnostic"] = _excerpt(diagnostic, 160)
        details.append(row)

    reproduction = None
    if issue_reproduction is not None:
        reproduction = {
            key: issue_reproduction.get(key)
            for key in ("before", "after", "baseline_reproduced", "after_no_crash", "after_assertions_passed")
        }
        if "status" in issue_reproduction:
            reproduction.update(
                {
                    key: issue_reproduction[key]
                    for key in (
                        "kind", "status", "reason", "expected_diagnostics", "before_diagnostics",
                        "after_diagnostics", "missing_diagnostics", "unexpected_diagnostics", "evidence_lines",
                    )
                    if key in issue_reproduction
                }
            )
        if reported_error:
            reproduction["reported_error"] = _excerpt(reported_error, 160)

    return {
        "candidate_revision": _excerpt(str(after.get("revision", "unknown")), 80),
        "issue_reproduction": reproduction,
        "visible_test_counts": comparison["counts"],
        "all_paired_visible_tests_passed_after": comparison["all_observed_pass"],
        "test_details": details,
        "omitted_details": max(0, len(priority) - len(details)),
    }
