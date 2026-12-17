"""B-only pacing. Compare completed turns on the same tracked diff, keeping the first observation."""

import re
import time
from collections import deque
from dataclasses import dataclass, field
from hashlib import sha256

from ...agents.default import DefaultAgent
from ..guidance import GuidedAgent, Guidance
from .progress import MARKER, SUBMIT

ADAPTIVE_TRACE = "B-Trace-Adaptive"
GUIDE = (
    "Batch related reads and keep output focused. Aim for about 12 calls, spending extra calls on concrete failures. "
    "Verify the reported case and a nearby regression, then review and submit the source diff."
)
# Hash staged and unstaged changes inside the existing isolated shell. Never transmit the diff here.
SNAPSHOT = "bash -o pipefail -c 'git --no-pager diff --no-ext-diff --no-textconv HEAD -- 2>/dev/null | sha256sum'"
EMPTY = sha256(b"").hexdigest()
INSPECT = re.compile(r"^\s*git\s+(?:diff|status)\b[^;&\n>]*$")
DURATION = re.compile(r"(?m)(\b(?:passed|failed|skipped|errors?) in |^Ran \d+ tests? in )\d+(?:\.\d+)?s\b")


def regression_hint(hints: Guidance) -> str:
    """Use B's existing test ranking, keeping only tests that reference a retrieved symbol."""
    if not hints.tests or hints.tests.revision != hints.ranked.revision:
        return ""
    linked = {node for node, _ in hints.tests.graph["edges"]}
    tests = [row["id"] for row in hints.tests.candidates if row["id"] in linked][:2]
    if not tests:
        return ""
    return "\nPotential public pytest nodes (verify relevance and collection): " + " ".join(tests)


@dataclass
class Pace:
    history: deque[tuple[int, str]] = field(default_factory=lambda: deque(maxlen=6))
    revision: str | None = EMPTY
    checkpoint: int = 8
    inspections: int = 0
    events: list[dict] = field(default_factory=list)
    masked: int = 0

    def observe(self, step: int, turns: list[tuple[str, str, int]], revision: str | None, left: int) -> str:
        changed = revision != self.revision
        if changed or revision is None:
            self.history.clear()
            self.inspections = 0
            self.revision = revision
            self.checkpoint = max(self.checkpoint, step + 4)
        if not turns or left <= 0:
            return ""
        normalized = [(cmd.strip(), DURATION.sub(r"\1?s", out), rc) for cmd, out, rc in turns]
        key = sha256(repr(normalized).encode()).hexdigest()
        self.history.append((step, key))
        keys = [entry for _, entry in self.history]
        inspecting = all(INSPECT.fullmatch(cmd) for cmd, _, _ in turns)
        self.inspections = self.inspections + 1 if inspecting and not changed else 0
        cycle = len(keys) >= 4 and keys[-4:-2] == keys[-2:]
        missed = any(MARKER in cmd and (rc or MARKER in out.splitlines()) for cmd, out, rc in turns)
        seen = [e["reason"] for e in self.events]
        edited = revision not in (None, EMPTY)
        if missed and "submission" not in seen:
            reason = "submission"
            note = "That did not submit. Check that patch.txt contains the latest nonempty source diff. " + SUBMIT
        elif left <= 3 and "reserve" not in seen:
            reason = "reserve"
            note = f"Budget is tight (about {left} calls left). Check the source diff and submit if verified."
        elif (self.inspections >= 3 or cycle or keys.count(key) >= 3) and seen.count("loop") < 2:
            reason = "loop"
            note = "Repeated inspection without progress. "
            if revision == EMPTY:
                note += "No tracked diff. Confirm the working directory, tracked source paths and untracked files."
            else:
                note += "Check a different hypothesis or caller. If verified, review the diff and submit."
        elif step >= self.checkpoint and revision is not None and left > 3:
            reason = "verify" if edited else "focus"
            if reason in seen:
                return ""
            if edited:
                note = "Verify the changed behavior and the nearest regression. If both pass, review the diff and submit."
            else:
                note = "Trace one failing input to the first wrong value. Make the smallest source edit that fixes it."
        else:
            return ""
        self.events.append(dict(step=step, reason=reason, remaining=left, edited=edited))
        self.history.clear()
        self.inspections = 0
        self.checkpoint = max(self.checkpoint, step + 4)
        return note


class AdaptiveBehavior:
    progress_feedback = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pace = Pace()
        self.previous: tuple[str, str, int] | None = None

    def remaining(self, last_cost: float) -> int:
        steps = self.n_calls
        available = self.config.step_limit - steps if self.config.step_limit else 10**6
        if self.config.wall_time_limit_seconds and steps:
            elapsed = time.time() - self._start_time
            seconds = self.config.wall_time_limit_seconds - elapsed
            available = min(available, max(1, int(seconds / max(1, elapsed / steps))))
        if self.config.cost_limit and self.cost and steps:
            cost_per_step = max(self.cost / steps, last_cost)
            available = min(available, max(1, int((self.config.cost_limit - self.cost) / cost_per_step)))
        return available

    def execute_actions(self, message: dict) -> list[dict]:
        results = super().execute_actions(message)
        turns = [
            (a["command"], m["extra"].get("raw_output", m["content"]), m["extra"]["returncode"])
            for a, m in zip(message["extra"]["actions"], results)
            if m.get("extra", {}).get("returncode") is not None
        ]
        status = self.env.execute({"command": SNAPSHOT}, timeout=5)
        match = re.fullmatch(r"([0-9a-f]{64})\s+\*?-\s*", status["output"])
        revision = match[1] if match and status["returncode"] == 0 else None
        # Only compact an exact consecutive repeat. The original and raw output stay in the trajectory.
        if revision and len(turns) == len(results) == 1 and len(turns[0][1]) > 700:
            signature = sha256(repr(turns).encode()).hexdigest()
            if self.previous and self.previous[:2] == (revision, signature):
                results[0]["content"] = f"Same command, exit code and output as call {self.previous[2]}. See above."
                self.pace.masked += 1
            else:
                self.previous = revision, signature, self.n_calls
        else:
            self.previous = None
        if self.progress_feedback:
            left = self.remaining(message["extra"].get("cost", 0.0))
            note = self.pace.observe(self.n_calls, turns, revision, left)
            if note:
                self.add_messages(self.model.format_message(role="user", content=note, extra={"source": "b46_progress"}))
        return results

    def serialize(self, *extra_dicts):
        stats = {"b46_progress": self.pace.events, "b46_masked": self.pace.masked}
        return super().serialize({"info": stats}, *extra_dicts)


class AdaptiveTraceAgent(AdaptiveBehavior, GuidedAgent):
    pass


class AdaptiveWithoutFeedback(AdaptiveTraceAgent):
    progress_feedback = False


class AdaptiveOnlyAgent(AdaptiveBehavior, DefaultAgent):
    pass
