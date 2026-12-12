"""Track evidence of progress independently of C restores and repeated commands."""

from dataclasses import dataclass, field


@dataclass
class StallWindow:
    last: int = 0
    snapshots: int = 0
    seen: set[tuple[int, str, str]] = field(default_factory=set)
    warned: bool = False

    def observe(
        self, step: int, count: int, outcomes: dict[tuple[int, str], str], *, active: bool, repeated: bool
    ) -> str:
        evidence = {(i, k, v) for (i, k), v in outcomes.items() if v in ("PASSED", "FAILED")}
        if count > self.snapshots or evidence - self.seen:
            self.last = step
            self.snapshots = count
            self.seen.update(evidence)
        if not active:
            return ""
        idle = step - self.last
        if idle >= (10 if repeated else 14):
            return "stalled"
        if idle >= 6 and not self.warned:
            self.warned = True
            return "warn"
        return ""
