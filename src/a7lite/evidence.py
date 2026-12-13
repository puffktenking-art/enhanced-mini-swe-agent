"""B4.6 + A Frontier: check qualification, structured diagnosis summary, frontier selection, and progress guard."""
from .patch.diagnosis import CheckLog, changed_regions, classify, parse as parse_log


def is_setup_crash(output: str) -> bool:
    """True when a probe raises a non-assertion error entirely inside probe.py before calling repo code."""
    parsed = parse_log(CheckLog(output=output, returncode=1))
    if not parsed.locations or not parsed.types or "AssertionError" in parsed.types:
        return False
    return all(
        loc.path in {"probe.py", "<string>"} or loc.path.endswith("/probe.py")
        for loc in parsed.locations
    )


def qualify_check(role: str, kind: str, base: dict) -> tuple[bool, str]:
    """Ensure issue checks fail in repo/assertion logic on base and control checks pass on base."""
    status = base.get("status", "unknown")
    output = base.get("output", "")
    if role == "control":
        if status != "pass":
            return False, "Control check did not pass on original code; fix it or use an existing passing repo test."
        return True, ""
    if role == "issue":
        if status == "pass":
            return False, "Issue check passed on original code; it does not reproduce the bug."
        if status == "unknown":
            return False, "Issue check was inconclusive on original code (import, syntax, or environment error)."
        if kind == "probe" and status == "fail" and is_setup_crash(output):
            return False, "Probe crashed in test setup before calling repository code; fix probe arguments."
        return True, ""
    return True, ""


def diagnose_check(result: dict, patch: str = "", before_result: dict | None = None) -> dict:
    """Summarize failure type, repo vs probe locations, and whether edited lines were hit."""
    output = result.get("output", "")
    log = CheckLog(
        output=output,
        returncode=result.get("returncode"),
        before_status={"check": before_result.get("status", "")} if before_result else {},
        statuses={"check": result.get("status", "")},
    )
    parsed = parse_log(log)
    kind_cls, _, _ = classify(log, parsed)
    repo_locs, probe_locs, raw_repo_locs = [], [], []
    for loc in parsed.locations:
        norm = loc.path.replace("\\", "/").removeprefix("/testbed/").removeprefix("./")
        if norm in {"probe.py", "<string>"} or norm.endswith("/probe.py"):
            probe_locs.append(f"{norm}:{loc.line}")
        else:
            repo_locs.append(f"{norm}:{loc.line} {loc.symbol}".strip())
            raw_repo_locs.append((norm, loc.line, loc.symbol))
    regions = changed_regions(patch) if patch else []
    hit_edit = any(
        path == rpath and rlo - 3 <= line <= rhi + 3
        for path, line, _ in raw_repo_locs
        for rpath, rlo, rhi in regions
    )
    return {
        "error_type": kind_cls,
        "repo_locations": list(dict.fromkeys(repo_locs))[:4],
        "probe_locations": list(dict.fromkeys(probe_locs))[:2],
        "assertions": parsed.assertions[:2],
        "evidence": [line[:200] for line in parsed.evidence[-4:]],
        "hit_changed_region": hit_edit,
        "raw_locations": raw_repo_locs,
    }


def frontier_score(pairs: list[dict], verdict_fn) -> tuple[int, int, int, int, int, int, int]:
    """Compare snapshots by non-regression, verification, fixed issue checks, kept controls, evidence, and fewer failures."""
    no_regression = int(not any(p["before"] == "pass" and p["after"] == "fail" for p in pairs))
    verified = int(verdict_fn(pairs) == "VERIFIED")
    fixed = sum(1 for p in pairs if p["role"] == "issue" and p["before"] == "fail" and p["after"] == "pass")
    kept = sum(1 for p in pairs if p["role"] == "control" and p["before"] == "pass" and p["after"] == "pass")
    known = sum(1 for p in pairs if p["after"] != "unknown")
    has_evidence = int(known > 0)
    not_failed = -sum(1 for p in pairs if p["after"] == "fail")
    return (no_regression, verified, fixed, kept, has_evidence, not_failed, known)


def select_frontier(ws, checks, verdict_fn, use_frontier: bool) -> tuple[str, str]:
    """Select the best non-regressed snapshot from ws.history, never reverting to untested drafts over tested code."""
    original = ws.active
    if not use_frontier:
        if checks.status(ws.diff()) == "VERIFIED":
            return original, ""
        candidates = []
        for version in ws.history:
            ws.restore(version)
            diff = ws.diff()
            if diff:
                pairs = checks.pairs(diff)
                status = verdict_fn(pairs)
                priority = {"VERIFIED": 3, "UNKNOWN": 2, "FAILED": 1, "REGRESSION": 0}[status]
                has_evidence = int(any(p["after"] != "unknown" for p in pairs))
                if priority:
                    candidates.append((has_evidence, priority, version == original, int(version[1:]), version))
        chosen = max(candidates)[-1] if candidates else "base"
        ws.restore(chosen)
        return chosen, ("Restored earlier candidate" if chosen != original else "")

    orig_diff = ws.diff()
    orig_score = frontier_score(checks.pairs(orig_diff), verdict_fn) if orig_diff else (0, 0, 0, 0, 0, 0, 0)
    candidates = []
    for version in ws.history:
        ws.restore(version)
        diff = ws.diff()
        if not diff:
            continue
        score = frontier_score(checks.pairs(diff), verdict_fn)
        if score[0] == 1:  # no regression
            candidates.append((score, version == original, int(version[1:]), version))
    if not candidates:
        ws.restore("base")
        return "base", ("All non-empty candidates introduced a regression" if original != "base" else "")
    best_score, _, _, best_version = max(candidates)
    if best_version != original and (not orig_diff or orig_score[0] == 0 or best_score > orig_score):
        ws.restore(best_version)
        return best_version, f"Selected {best_version} with stronger verification frontier {best_score}"
    ws.restore(original)
    return original, ""


class ProgressTracker:
    """Detect repeated identical check failures on unchanged code."""

    def __init__(self):
        self.counts: dict[tuple[str, str, str, str], int] = {}

    def record(self, diff_sha: str, kind: str, body: str, status: str) -> str:
        key = (diff_sha, kind, body, status)
        self.counts[key] = self.counts.get(key, 0) + 1
        if status == "fail" and self.counts[key] >= 2:
            return "Same source and check failed repeatedly. Change hypothesis, code, or check before retrying."
        return ""
