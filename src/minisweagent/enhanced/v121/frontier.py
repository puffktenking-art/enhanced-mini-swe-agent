"""Compare against the incumbent while preserving demonstrated public behavior."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    accepted: bool
    reason: str
    restored: int
    remaining: int
    improvements: int


def decide(base: dict, current: dict, candidate: dict, checks: list[dict]) -> Decision:
    """Allow partial recovery only with independent evidence that the reported bug stays fixed."""
    if not base or base.keys() != current.keys() or base.keys() != candidate.keys():
        raise ValueError("Visible tests must be comparable")
    if any(
        s not in {"passed", "failed", "error", "skipped"} for run in (base, current, candidate) for s in run.values()
    ):
        raise ValueError("Invalid visible outcome")
    regressions = {k for k in base if base[k] == "passed" and current[k] == "failed"}
    recovered = {k for k in regressions if candidate[k] == "passed"}
    missed = {k for k in base if base[k] == "passed" and candidate[k] != "passed"}
    better = supported = 0
    blocked = ""
    for c in checks:
        a, b, d = c["base"], c["current"], c["candidate"]
        if c["kind"] not in {"issue", "control", "paired"} or not {a, b, d} <= {"passed", "failed", "probe_error"}:
            raise ValueError("Invalid public check")
        if (b == "passed" or (c["kind"] == "control" and a == "passed")) and d != "passed":
            blocked = "lost_check"
        if c["kind"] in {"issue", "paired"} and a == "failed" and b == "passed" and d == "passed":
            supported += 1
        if (
            b == "failed"
            and d == "passed"
            and (
                (a == "failed" and c["kind"] in {"issue", "paired"})
                or (a == "passed" and c["kind"] in {"control", "paired"})
            )
        ):
            better += 1
    if any(s == "passed" and candidate[k] != "passed" for k, s in current.items()):
        blocked = "lost_visible"
    if any(current[k] in {"passed", "failed"} and candidate[k] in {"skipped", "error"} for k in base):
        blocked = "missing_visible"
    if not blocked and missed and (not recovered or not supported):
        blocked = "unproven_partial"
    if not blocked and not recovered and not better:
        blocked = "no_gain"
    reason = blocked or ("partial_recovery" if missed else "verified_gain")
    return Decision(not blocked, reason, len(recovered), len(missed), better)
