"""Budgeted regression selection at the agent's explicit submit request."""
from collections import defaultdict
from pathlib import PurePosixPath

from ..workspace import digest
from .control_selection import affected, public_catalog, tokens
from .differential import CONTROL_PASS, ENV_ERROR, FIXED, INVALID_TEST, REGRESSION


def regression_candidates(files, base, patch, index):
    risks = {}
    for risk in affected(files, patch) + affected(base, patch, original=True):
        key = risk["path"], risk["symbol"]
        prior = risks.setdefault(key, risk)
        prior["options"].update(risk["options"])
        prior["signals"].update(risk["signals"])
    weights = {}
    candidates = defaultdict(set)
    for key, risk in risks.items():
        function = (*key, "")
        weights[function] = 1
        for option in risk["options"]:
            weights[(*key, option)] = 2
        module = PurePosixPath(risk["path"]).stem
        for info, words, _, calls in public_catalog(index):
            path = info["path"]
            nearby = PurePosixPath(path).stem.removeprefix("test_").removeprefix("unittest_") == module
            if risk["api"] not in calls or not (nearby or risk["owner"] & words.keys()
                                                or risk["signals"] & words.keys()):
                continue
            node = "::".join((path, *info["symbol"].split(".")))
            candidates[node].add(function)
            candidates[node].update((*key, option) for option in risk["options"] & words.keys())
    return weights, candidates


def select_next(candidates, uncovered, weights, attempted, costs):
    ranked = [(sum(weights[key] for key in risks & uncovered) / max(costs[node], 0.01), node)
              for node, risks in candidates.items() if node not in attempted and risks & uncovered]
    return min(ranked, key=lambda item: (-item[0], item[1]))[1] if ranked else None


def adaptive_controls(workspace, patch, index, checks, event, *, limit=2):
    """Return evidence for this patch or None to use the legacy submit review."""
    sha = digest(patch)
    evidence = checks.evidence_store.by_sha.get(sha, {})
    if not any(row["classification"] == FIXED for row in evidence.values()):
        return None
    try:
        weights, candidates = regression_candidates(workspace.files, workspace.base, patch, index)
    except SyntaxError:
        weights, candidates = {}, {}
    uncovered = set(weights)
    attempted = {body for (kind, body) in evidence if kind == "pytest"}
    passed = {body for (kind, body), row in evidence.items()
              if kind == "pytest" and row["classification"] == CONTROL_PASS and body in candidates}
    for node in passed:
        uncovered.difference_update(candidates[node])

    targets, regressions = [], []
    base_sha = digest("")
    for _ in range(limit):
        remaining = checks.limit - checks.runs
        costs = {}
        for node in candidates:
            key = "pytest", node
            original = checks.cache.get((base_sha, *key))
            if ((original is not None and original.get("status") != "pass")
                    or checks.specs.get(key) == "issue"):
                continue
            needed = int(original is None) + int((sha, *key) not in checks.cache)
            if needed <= remaining:
                costs[node] = max(needed, 0.01)
        eligible = {node: candidates[node] for node in costs}
        node = select_next(eligible, uncovered, weights, attempted, costs)
        if node is None:
            break
        attempted.add(node)
        targets.append(node)
        remaining_before = remaining
        try:
            result = checks.run(patch, "pytest", node, "control")
        except ValueError as exc:
            event("adaptive_check", sha=sha, target=node, classification="unavailable", reason=str(exc))
            continue
        verdict = result.get("classification")
        event("adaptive_check", sha=sha, target=node, classification=verdict,
              checks_used=remaining_before - (checks.limit - checks.runs))
        if verdict == CONTROL_PASS:
            passed.add(node)
            uncovered.difference_update(candidates[node])
        elif verdict == REGRESSION:
            regressions.append({"target": node, "output": result.get("diff_summary", "")})
            break

    summary = checks.evidence_store.snapshot_summary(sha, coverage_gap=checks.gap(patch))
    blocked_checks = {INVALID_TEST, ENV_ERROR}
    issue_check_uncertain = any(row["role"] == "issue" and row["classification"] in blocked_checks
                                for row in checks.evidence_store.by_sha.get(sha, {}).values())
    strong = bool(passed) and not uncovered and not issue_check_uncertain and summary["status"] == "VERIFIED"
    event("adaptive_submit", sha=sha, strong=strong, uncovered=sorted(uncovered), passed=sorted(passed),
          regressions=len(regressions), local_status=summary["status"])
    return dict(targets=targets, passed=len(passed), regressions=regressions, strong=strong)
