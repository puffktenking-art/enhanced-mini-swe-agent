"""B4.6 V7. Decide from paired, visible checks on immutable candidates. No model calls."""

import hashlib
from dataclasses import dataclass, field
from enum import Enum

from .controller import Action


class Status(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class Kind(str, Enum):
    BEHAVIOR = "behavior"
    REGRESSION = "regression"
    TEST_ERROR = "test_error"
    ENVIRONMENT = "environment"
    SMOKE = "smoke"


@dataclass(frozen=True)
class Check:
    name: str
    candidate: str
    before_input: str
    after_input: str
    before: Status
    after: Status
    kind: Kind = Kind.BEHAVIOR
    requirement: str = "issue"
    new_location: str = ""
    wrong_value: bool = False

    @property
    def paired(self) -> bool:
        return bool(self.before_input) and self.before_input == self.after_input


@dataclass(frozen=True)
class Review:
    action: Action
    status: Status
    reason: str
    candidate: str
    missing: tuple[str, ...] = ()
    location: str = ""
    target: str = ""

    @property
    def verified(self) -> bool:
        return self.action == Action.FINALIZE and self.status == Status.PASS


def digest(diff: str) -> str:
    return hashlib.sha256(diff.encode("utf-8")).hexdigest()


@dataclass
class EvidenceController:
    """Per-task policy. Every review receives all *current* observations, including failed ones."""

    requirements: frozenset[str] = frozenset({"issue"})
    regressions: frozenset[str] = frozenset()
    max_repeated: int = 3
    max_searches: int = 2
    prefer_latest: bool = False
    history: list[Review] = field(default_factory=list, init=False)
    _attempts: dict[tuple, int] = field(default_factory=dict, init=False)
    _searches: set[str] = field(default_factory=set, init=False)
    _viable: dict[str, tuple[int, int, int]] = field(default_factory=dict, init=False)

    def __post_init__(self):
        if not self.requirements or "" in self.requirements or self.max_repeated < 1 or self.max_searches < 0:
            raise ValueError("Declare the required behavior and nonnegative limits")

    @property
    def best(self) -> str:
        keys = reversed(self._viable) if self.prefer_latest else self._viable
        return max(keys, key=self._viable.get, default="")

    def decide(
        self,
        diff: str,
        checks: list[Check],
        *,
        valid: bool = True,
        located: bool = True,
        remaining: bool = True,
        rollback_to: str = "",
    ) -> Review:
        candidate = digest(diff)
        current = [c for c in checks if c.candidate == candidate]
        paired = [c for c in current if c.paired and c.kind in {Kind.BEHAVIOR, Kind.REGRESSION}]
        fixed = {
            c.requirement
            for c in paired
            if c.kind == Kind.BEHAVIOR and c.before == Status.FAIL and c.after == Status.PASS
        }
        kept = {c.name for c in paired if c.kind == Kind.REGRESSION and c.before == c.after == Status.PASS}
        missing = tuple(sorted(self.requirements - fixed) + sorted(self.regressions - kept))
        regression = next((c for c in paired if c.before == Status.PASS and c.after == Status.FAIL), None)
        failed = [c for c in paired if c.kind == Kind.BEHAVIOR and c.before == c.after == Status.FAIL]
        unresolved = [
            c
            for c in current
            if c.after == Status.FAIL
            and c.kind in {Kind.BEHAVIOR, Kind.REGRESSION}
            and (not c.paired or c.before == Status.UNKNOWN)
        ]
        signature = tuple(
            sorted(
                {
                    (
                        c.name,
                        c.kind.value,
                        c.requirement,
                        c.before.value,
                        c.after.value,
                        c.before_input,
                        c.after_input,
                        c.new_location,
                        c.wrong_value,
                    )
                    for c in current
                }
            )
        )
        state = (candidate, signature, valid, located)
        self._attempts[state] = self._attempts.get(state, 0) + 1

        def emit(action: Action, status: Status, reason: str, *, location: str = "", target: str = "") -> Review:
            if status == Status.FAIL or not valid or not diff.strip():
                self._viable.pop(candidate, None)
            else:
                self._viable[candidate] = (int(status == Status.PASS), len(fixed & self.requirements), len(kept))
            if action != Action.FINALIZE and (not remaining or self._attempts[state] >= self.max_repeated):
                why = "Budget exhausted" if not remaining else "No new evidence"
                action, reason, location, target = Action.STOP, f"{why}. {reason}", "", self.best
            if action == Action.SEARCH and location:
                self._searches.add(location)
            review = Review(action, status, reason, candidate, missing, location, target)
            self.history.append(review)
            return review

        if not located and not diff.strip():
            return emit(Action.SEARCH, Status.UNKNOWN, "No grounded location yet.")
        if not valid or not diff.strip():
            return emit(Action.PATCH, Status.FAIL, "Produce a nonempty, applicable, syntactically valid source patch.")
        if regression:
            if rollback_to and rollback_to != candidate:
                return emit(
                    Action.ROLLBACK,
                    Status.FAIL,
                    f"New regression in {regression.name}. Retest after restoring.",
                    target=rollback_to,
                )
            return emit(Action.PATCH, Status.FAIL, f"Fix the new regression in {regression.name}.")
        if failed:
            new = next((c.new_location for c in failed if c.new_location and c.new_location not in self._searches), "")
            if new and len(self._searches) < self.max_searches:
                return emit(Action.SEARCH, Status.FAIL, "Inspect new failure evidence.", location=new)
            if any(c.wrong_value for c in failed):
                return emit(Action.PATCH, Status.FAIL, "The expected value is still wrong. Revise the patch.")
            return emit(Action.DIAGNOSE, Status.FAIL, "The issue still reproduces on the candidate.")
        if unresolved:
            return emit(Action.TEST, Status.UNKNOWN, "Recheck the failure against the same original test inputs.")
        if missing:
            if any(c.kind in {Kind.ENVIRONMENT, Kind.TEST_ERROR} for c in current):
                return emit(Action.TEST, Status.UNKNOWN, "Repair the check or environment. No patch verdict.")
            return emit(Action.TEST, Status.UNKNOWN, "Collect paired evidence for the missing requirements.")
        return emit(Action.FINALIZE, Status.PASS, "All required visible checks passed on this patch.", target=candidate)
