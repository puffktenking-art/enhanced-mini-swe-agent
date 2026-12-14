"""4.6.3 Evidence Tracking: isolate invalid tests, preserve valid failures, guard pair budget."""
from a7lite.verification_lite.differential import (
    CONTROL_PASS,
    ENV_ERROR,
    FIXED,
    INVALID_TEST,
    PATCH_FAILURE,
    REGRESSION,
    UNCERTAIN,
)
from a7lite.workspace import digest


class EvidenceStore:
    """Per-snapshot structured verification evidence separated from raw noise."""

    def __init__(self):
        self.records = []
        self.by_sha = {}
        self.invalid_specs = set()

    def record(self, sha, role, kind, body, verdict_info):
        cls = verdict_info["classification"]
        entry = {
            "sha": sha,
            "role": role,
            "kind": kind,
            "body": body,
            "classification": cls,
            "valid": bool(verdict_info["valid"]),
            "signature": verdict_info["signature"],
            "summary": verdict_info["summary"],
            "excluded_from_verdict": cls in {INVALID_TEST, ENV_ERROR},
        }
        self.records.append(entry)
        self.by_sha.setdefault(sha, {})[kind, body] = entry
        if cls == INVALID_TEST:
            self.invalid_specs.add((kind, body))
        elif entry["valid"]:
            self.invalid_specs.discard((kind, body))
        return entry

    def is_invalid(self, kind, body):
        return (kind, body) in self.invalid_specs

    def can_start_pair(self, remaining_checks, base_cached, cand_cached):
        """Ensure sufficient container budget before starting an uncached base+candidate pair."""
        needed = (0 if base_cached else 1) + (0 if cand_cached else 1)
        if needed > remaining_checks:
            return (
                False,
                needed,
                f"Insufficient check budget: need {needed} check(s) for paired verification, only {remaining_checks} remaining.",
            )
        return True, needed, None

    def snapshot_summary(self, sha, has_patch=True, coverage_gap=None):
        entries = list(self.by_sha.get(sha, {}).values())
        counts = {
            "issue_fixed": 0,
            "control_passed": 0,
            "regressions": 0,
            "valid_failures": 0,
            "invalid_tests": 0,
            "env_errors": 0,
            "uncertain": 0,
        }
        for e in entries:
            cls = e["classification"]
            if cls == FIXED:
                counts["issue_fixed"] += 1
            elif cls == CONTROL_PASS:
                counts["control_passed"] += 1
            elif cls == REGRESSION:
                counts["regressions"] += 1
            elif cls == PATCH_FAILURE:
                counts["valid_failures"] += 1
            elif cls == INVALID_TEST:
                counts["invalid_tests"] += 1
            elif cls == ENV_ERROR:
                counts["env_errors"] += 1
            elif cls == UNCERTAIN:
                counts["uncertain"] += 1

        if not has_patch:
            status = "UNKNOWN"
        elif counts["regressions"] > 0 or counts["valid_failures"] > 0:
            status = "FAILED"
        elif counts["issue_fixed"] >= 1 and counts["control_passed"] >= 1 and not coverage_gap:
            status = "VERIFIED"
        elif counts["issue_fixed"] >= 1:
            status = "PARTIAL"
        else:
            status = "UNKNOWN"

        counts["status"] = status
        counts["coverage_gap"] = coverage_gap
        return counts

    def select_best_snapshot(self, history, gap_fn=None):
        """Select highest-evidence snapshot without letting invalid tests downgrade valid fixes."""
        best_ver = "base"
        best_key = (-1, -1, -1, -1, -1)
        for idx, (ver, patch) in enumerate(history.items()):
            gap = gap_fn(patch) if (gap_fn and patch) else None
            summary = self.snapshot_summary(digest(patch), has_patch=bool(patch), coverage_gap=gap)
            rank = {
                "VERIFIED": 4,
                "PARTIAL": 3,
                "UNKNOWN": 2 if patch else 0,
                "FAILED": 1 if patch and summary["regressions"] == 0 else -1,
            }.get(summary["status"], 0)
            key = (
                1 if summary["regressions"] == 0 else 0,
                rank,
                summary["issue_fixed"] + summary["control_passed"],
                -summary["valid_failures"],
                idx,
            )
            if key > best_key:
                best_key = key
                best_ver = ver
        best_patch = history.get(best_ver, "")
        best_gap = gap_fn(best_patch) if (gap_fn and best_patch) else None
        return best_ver, self.snapshot_summary(digest(best_patch), has_patch=bool(best_patch), coverage_gap=best_gap)
